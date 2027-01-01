"""Night shift: many images overnight, Qwen rates them and picks the best.

Steps (one night shift at a time):
1. **Images**: every prompt goes into the queue n times, each with its own seed, one
   group per prompt (contact sheet). The jobs run as "Render later": `nacht` (from the
   night hour in the settings until 7:00) or `netzteil` (at once). So the operating rules
   apply: only on power, after your own jobs, with a cool-down pause between two renders,
   battery pause and memory guard. `caffeinate` runs per render (engine.keep_awake).
2. **Rating**: when all images are done, Qwen3.6 in image mode (mlx-vlm) looks at every
   one on its own and gives 1-10 points with a one-sentence reason (in the UI
   language). Also only on power, after the cool-down pause and when none of your own
   jobs wait. If Qwen cannot see images, or its memory is not free for ten minutes, there is
   no rating and nothing is picked: the overview says why and you pick in the morning yourself. Whether Qwen's judgment is
   reliable is not measured; the overview calls it "Qwen's assessment".
3. **Pick**: the best images (`finals`: how many, default 3, from `MIN_FINAL_SCORE`
   points) get `auswahl: true`. Nothing is rendered again. The picks are spread over your
   prompts first (the best of each prompt, then the second best ...), so that three
   variants of the same motif do not win. Night shifts from before 3.0 rendered the picks
   once more; their `final_auftraege` stay readable.
4. **Overview**: in the morning the page shows numbers, the picks and all images by points.
   Studio reports "Night shift finished" (event `nachtschicht`, notification on the Mac).

Storage: `nachtschicht/<id>.json` in the data folder (folder 0700, files 0600).
API: see `register`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import secrets
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt

from . import enterprise, i18n
from .engine import SIZES
from .i18n import msg
from .jobs import ACTIVE_STATES, DONE, TERMINAL_STATES, WAITING, JobError
from .storage import filled, fitting, name_damaged, now_iso, read_json, unique_target, write_json

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio

log = logging.getLogger("studio.night_shift")

ID_RE = re.compile(r"^ns-[0-9a-f]{12}$")
MAX_PROMPTS = 8
MAX_PER_PROMPT = 12
MAX_DRAFTS = 48
MAX_FINALS = 3
DEFAULT_PER_PROMPT = 6
PROMPT_MAX = 2000
TITLE_MAX = 80
KEEP = 30
START_MODES = ("nacht", "netzteil")
# Formats as in image mode (keys from engine.SIZES)
FORMATS = tuple(SIZES)
# Below this many points no image is picked
MIN_FINAL_SCORE = 5
# Estimates for the duration (rating in image mode)
RATE_SECONDS = 20.0
LOAD_SECONDS = 30.0
POLL_SECONDS = 30.0
RATE_MAX_TOKENS = 300

# Phases
PLANNED = "geplant"
DRAFTING = "entwuerfe"
RATING = "bewerten"
FINALS = "finals"
FINISHED = "fertig"
CANCELLED = "abgebrochen"
ACTIVE_PHASES = (PLANNED, DRAFTING, RATING, FINALS)

# What a stored night shift may hold (a restored backup can bring any other kind), and what every reader relies on
_DRAFT = {**dict.fromkeys(("job_id", "sheet", "state", "image_id", "source_image_id", "error", "grund", "bewertung_fehler"), str),
          **dict.fromkeys(("nummer", "prompt_index", "seed", "punkte"), int)}
_SHIFT = {**dict.fromkeys(("titel", "format", "start", "projekt_id", "phase", "hinweis", "created_at", "updated_at", "started_at",
                           "rated_at", "finished_at"), str),
          **dict.fromkeys(("finals", "width", "height"), int), "bewertung": {"modus": str},
          "prompts": [{"prompt": str, "anzahl": int}], "entwuerfe": [_DRAFT], "final_auftraege": [_DRAFT]}
_SHIFT_NEEDS = {"titel": "", "format": "quer", "start": "nacht", "phase": FINISHED, "created_at": "", "finals": 0,
                "width": SIZES["quer"][0], "height": SIZES["quer"][1], "bewertung": {}, "prompts": [], "final_auftraege": []}
_DRAFT_NEEDS = {"nummer": 0, "prompt_index": 0}

i18n.register({
    # Prompt for rating drafts: the reason ("grund"/"reason") is shown in the UI, so it
    # asks for the UI language. parse_rating reads both key spellings.
    "prompt.nightshift.rate_system": {
        "en": "You rate images that an image model made, so that in the morning the best "
              "ones are on top. Check: Does the image match the prompt? Is text in the image "
              "spelled exactly as in the prompt? Are there image errors (hands, faces, bent lines, "
              "duplicated things)? How good are composition and light? Reply only with a JSON object, "
              'without Markdown, in exactly this form: {"score": 7, "reason": "one short English sentence"}. '
              "score is a whole number from 1 (unusable) to 10 (perfect). Be strict: 8 or more only for "
              "images without any visible error.",
        "de": "Du bewertest Bilder, die ein Bildmodell gemacht hat, damit am Morgen die besten oben "
              "stehen. Prüfe: Passt das Bild zum Prompt? Ist Schrift im Bild genau so "
              "geschrieben wie im Prompt? Gibt es Bildfehler (Hände, Gesichter, verbogene Linien, doppelte "
              "Dinge)? Wie gut sind Bildaufbau und Licht? Antworte ausschließlich mit einem JSON-Objekt, "
              'ohne Markdown, in genau dieser Form: {"punkte": 7, "grund": "ein kurzer deutscher Satz"}. '
              "punkte ist eine ganze Zahl von 1 (unbrauchbar) bis 10 (perfekt). Sei streng: 8 und mehr nur "
              "für Bilder ohne sichtbaren Fehler.",
    },
    "prompt.nightshift.rate_user": {
        "en": "Prompt of the image:\n{prompt}\n\nRate this image.",
        "de": "Prompt des Bildes:\n{prompt}\n\nBewerte dieses Bild.",
    },
    # Errors (HTTP details)
    "nightshift.prompts_missing": {"en": "The ideas are missing.", "de": "Die Ideen fehlen."},
    "nightshift.count_not_number": {
        "en": "The number of images is not a number.",
        "de": "Die Zahl der Bilder ist keine Zahl.",
    },
    "nightshift.per_prompt_range": {"en": "1 to {max} images per idea.", "de": "Je Idee 1 bis {max} Bilder."},
    "nightshift.prompt_needed": {"en": "Write down at least one idea.", "de": "Schreib mindestens eine Idee auf."},
    "nightshift.too_many_prompts": {
        "en": "At most {max} ideas per night shift.",
        "de": "Höchstens {max} Ideen pro Nachtschicht.",
    },
    "nightshift.too_many_drafts": {
        "en": "At most {max} images per night (now {total}).",
        "de": "Höchstens {max} Bilder pro Nacht (jetzt {total}).",
    },
    "nightshift.unknown_format": {"en": "Unknown format.", "de": "Unbekanntes Format."},
    "nightshift.finals_range": {
        "en": "Choose the best images: 0 to {max}.",
        "de": "Beste Bilder auswählen: 0 bis {max}.",
    },
    "nightshift.start_modes": {
        "en": "Start: “nacht” (at night) and “netzteil” (on power) are allowed.",
        "de": "Start: erlaubt sind „nacht“ und „netzteil“.",
    },
    "nightshift.exists": {
        "en": "There is already a night shift. Cancel it or wait until it is finished.",
        "de": "Es gibt schon eine Nachtschicht. Brich sie ab oder warte, bis sie fertig ist.",
    },
    "nightshift.not_found": {"en": "This night shift does not exist (anymore).", "de": "Diese Nachtschicht gibt es nicht (mehr)."},
    "nightshift.already_finished": {"en": "This night shift has already finished.", "de": "Diese Nachtschicht ist schon beendet."},
    "nightshift.drafts_done": {"en": "The images are already done.", "de": "Die Bilder sind schon fertig."},
    "nightshift.cancel_first": {"en": "Cancel the night shift first.", "de": "Brich die Nachtschicht zuerst ab."},
    # States and notes (shown on the night shift)
    "nightshift.job_gone": {"en": "The job has disappeared.", "de": "Der Auftrag ist verschwunden."},
    "nightshift.no_draft_ready": {
        "en": "None of the images got finished. What went wrong is shown on the jobs.",
        "de": "Keines der Bilder ist fertig geworden. Was schiefging, steht bei den Aufträgen.",
    },
    "nightshift.no_vision": {
        "en": "The chat model cannot look at images here (its image part is missing). "
              "So there is no rating: pick the best images yourself.",
        "de": "Das Chatmodell kann hier keine Bilder ansehen (sein Bild-Teil fehlt). "
              "Darum gibt es keine Bewertung: Such dir die besten Bilder selbst aus.",
    },
    "nightshift.finals_failed.one": {
        "en": "{count} image could not be finished.",
        "de": "{count} Bild ließ sich nicht fertigstellen.",
    },
    "nightshift.finals_failed.other": {
        "en": "{count} images could not be finished.",
        "de": "{count} Bilder ließen sich nicht fertigstellen.",
    },
    "nightshift.gate.paused": {
        "en": "The queue is paused. Resume it, then the images are rated.",
        "de": "Die Warteschlange ist pausiert. Setz sie fort, dann werden die Bilder bewertet.",
    },
    "nightshift.gate.cooldown": {
        "en": "Cool-down pause after the last image, then the rating starts.",
        "de": "Abkühlpause nach dem letzten Bild, dann beginnt die Bewertung.",
    },
    "nightshift.gate.own_jobs": {
        "en": "The rating starts as soon as your own jobs are finished.",
        "de": "Die Bewertung beginnt, sobald deine eigenen Aufträge fertig sind.",
    },
    "nightshift.gate.power": {
        "en": "Waiting for power, then the images are rated.",
        "de": "Wartet aufs Netzteil, dann werden die Bilder bewertet.",
    },
    "nightshift.gate.memory_critical": {
        "en": "Waiting for memory (memory pressure critical), then the rating starts.",
        "de": "Wartet auf Arbeitsspeicher (Speicherdruck kritisch), dann beginnt die Bewertung.",
    },
    "nightshift.gate.memory_low": {
        "en": "Waiting for memory, then the rating starts. Close other apps if it takes long.",
        "de": "Wartet auf Arbeitsspeicher, dann beginnt die Bewertung. Schließ andere Apps, wenn es dauert.",
    },
    "nightshift.no_memory": {
        "en": "For {minutes} minutes there was too little free memory to load the chat model (at least {needed} must be "
              "free). So there is no rating: pick the best images yourself.",
        "de": "{minutes} Minuten lang war zu wenig Arbeitsspeicher frei, um das Chatmodell zu laden (mindestens {needed} "
              "müssen frei sein). Darum gibt es keine Bewertung: Such dir die besten Bilder selbst aus.",
    },
    "nightshift.no_memory_rest": {
        "en": "For {minutes} minutes there was too little free memory to load the chat model (at least {needed} must be "
              "free). So not all images have a rating (rated: {count}).",
        "de": "{minutes} Minuten lang war zu wenig Arbeitsspeicher frei, um das Chatmodell zu laden (mindestens {needed} "
              "müssen frei sein). Darum sind nicht alle Bilder bewertet (bewertet: {count}).",
    },
    "nightshift.image_gone": {
        "en": "The image is no longer in the gallery.",
        "de": "Das Bild liegt nicht mehr in der Galerie.",
    },
    "nightshift.rate_failed": {
        "en": "The chat model could not rate this image.",
        "de": "Das Chatmodell konnte dieses Bild nicht bewerten.",
    },
    "nightshift.no_score": {"en": "The answer contained no score.", "de": "Die Antwort enthielt keine Punktzahl."},
    "nightshift.rating_failed": {
        "en": "The chat model could not rate the images. Pick the best ones yourself.",
        "de": "Das Chatmodell konnte die Bilder nicht bewerten. Such dir die besten selbst aus.",
    },
    "nightshift.no_good_draft": {
        "en": "No image got {min} points or more. So none was picked.",
        "de": "Kein Bild bekam {min} oder mehr Punkte. Darum ist keines ausgewählt.",
    },
    "nightshift.cancelled": {
        "en": "You cancelled the night shift. Finished images stay in the gallery.",
        "de": "Du hast die Nachtschicht abgebrochen. Fertige Bilder bleiben in der Galerie.",
    },
})

# German prompt, kept for old imports; rate_messages() follows the language
RATE_SYSTEM = i18n.msg("prompt.nightshift.rate_system", "de")


def rate_system(lang: str | None = None) -> str:
    return msg("prompt.nightshift.rate_system", lang)


class NachtschichtError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _line(text: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def rate_messages(prompt: str, image_path: str, lang: str | None = None) -> list[dict[str, Any]]:
    """Messages for rating one image; the reason comes back in `lang` (default: current language)."""
    return [
        {"role": "system", "content": rate_system(lang)},
        {"role": "user", "content": msg("prompt.nightshift.rate_user", lang, prompt=prompt), "images": [image_path]},
    ]


def parse_rating(text: str) -> tuple[int | None, str]:
    """Read Qwen's answer: (score 1–10 or None, reason). German and English keys and phrasings."""
    raw = (text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```\s*$", "", raw)
    data: Any = None
    a, b = raw.find("{"), raw.rfind("}")
    if 0 <= a < b:
        try:
            data = json.loads(raw[a : b + 1])
        except (ValueError, RecursionError):
            data = None
    score: Any = None
    grund = ""
    if isinstance(data, dict):
        score = data.get("punkte", data.get("score"))
        grund = _line(data.get("grund") or data.get("reason"), 240)
    if score is None:
        m = (re.search(r"(\d{1,2})(?:[.,]\d)?\s*(?:/\s*10\b|von 10\b|out of 10\b)", raw, re.IGNORECASE)
             or re.search(r"(?:punkte|score)\W{0,4}(\d{1,2})\b", raw, re.IGNORECASE)
             or re.match(r"\s*(\d{1,2})\b", raw))
        score = m.group(1) if m else None
        if not grund:
            grund = _line(re.sub(r"[{}\"]", "", raw), 240)
    try:
        value = int(round(float(str(score).replace(",", "."))))
    except (TypeError, ValueError, OverflowError):  # 1e999 is infinite
        return None, grund
    if not 1 <= value <= 10:
        return None, grund
    return value, grund


def pick_finals(drafts: list[dict[str, Any]], count: int, min_score: int = MIN_FINAL_SCORE) -> list[dict[str, Any]]:
    """The best drafts, spread over the prompts first (best of each prompt, then second best …)."""
    by_prompt: dict[int, list[dict[str, Any]]] = {}
    for d in drafts:
        if d.get("image_id") and isinstance(d.get("punkte"), int) and d["punkte"] >= min_score:
            by_prompt.setdefault(int(d.get("prompt_index") or 0), []).append(d)
    for items in by_prompt.values():
        items.sort(key=lambda d: (-d["punkte"], d.get("nummer") or 0))
    chosen: list[dict[str, Any]] = []
    rank = 0
    while len(chosen) < count and any(len(v) > rank for v in by_prompt.values()):
        layer = [v[rank] for v in by_prompt.values() if len(v) > rank]
        layer.sort(key=lambda d: (-d["punkte"], d.get("nummer") or 0))
        chosen.extend(layer[: count - len(chosen)])
        rank += 1
    return chosen


class NachtschichtStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.trash = root / "papierkorb"

    def _ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)

    def _path(self, ns_id: str) -> Path | None:
        if not ID_RE.match(ns_id or ""):
            return None
        return self.root / f"{ns_id}.json"

    def get(self, ns_id: str) -> dict[str, Any] | None:
        path = self._path(ns_id)
        if path is None:
            return None
        data = fitting(read_json(path), _SHIFT)
        if data is None or data.get("id") != ns_id or data.get("entwuerfe") is None:
            return None
        data = filled(data, _SHIFT_NEEDS)
        data["bewertung"] = filled(data["bewertung"], {"modus": "keine"})
        data["prompts"] = [filled(p, {"prompt": "", "anzahl": 0}) for p in data["prompts"]]
        for key in ("entwuerfe", "final_auftraege"):
            data[key] = [{"job_id": None, **filled(d, _DRAFT_NEEDS)} for d in data[key]]
        return data

    def list(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        out = []
        for path in self.root.glob("ns-*.json"):
            ns = self.get(path.stem)
            if ns is not None:
                out.append(ns)
            else:
                name_damaged(log, path)
        out.sort(key=lambda n: n["created_at"], reverse=True)
        return out

    def save(self, ns: dict[str, Any]) -> dict[str, Any]:
        self._ensure()
        path = self._path(ns["id"])
        assert path is not None
        ns["updated_at"] = now_iso()
        write_json(path, ns, mode=0o600)
        return ns

    def delete(self, ns_id: str) -> bool:
        path = self._path(ns_id)
        if path is None or not path.exists():
            return False
        self.trash.mkdir(parents=True, exist_ok=True)
        self.trash.chmod(0o700)
        shutil.move(str(path), str(unique_target(self.trash, path.name)))
        return True

    def prune(self) -> None:
        """Keep only the newest `KEEP` finished night shifts (older ones go to the Trash)."""
        done = [n for n in self.list() if n.get("phase") not in ACTIVE_PHASES]
        for ns in done[KEEP:]:
            self.delete(ns["id"])


class Nachtschicht:
    def __init__(self, studio: "Studio") -> None:
        self.studio = studio
        self.store = NachtschichtStore(studio.settings.data_path("night_shift"))
        self._wake = asyncio.Event()
        # Night shift -> running rating (Qwen run), to stop it when cancelling
        self.rating: dict[str, Any] = {}
        self._cancelled: set[str] = set()
        # Since when only the memory is missing for the rating (betrieb.clock), None: it is not
        self._no_memory_since: float | None = None
        studio.jobs.watchers.append(self.on_job)

    # ---- Create -------------------------------------------------------------------
    def active(self) -> dict[str, Any] | None:
        return next((n for n in self.store.list() if n.get("phase") in ACTIVE_PHASES), None)

    def check(self, data: dict[str, Any]) -> dict[str, Any]:
        prompts_in = data.get("prompts")
        if not isinstance(prompts_in, list):
            raise NachtschichtError(422, msg("nightshift.prompts_missing"))
        prompts = []
        for item in prompts_in:
            text = _line(item.get("prompt") if isinstance(item, dict) else item, PROMPT_MAX)
            if not text:
                continue
            n = item.get("anzahl", data.get("je_prompt")) if isinstance(item, dict) else data.get("je_prompt")
            try:
                n = int(n if n is not None else DEFAULT_PER_PROMPT)
            except (TypeError, ValueError):
                raise NachtschichtError(422, msg("nightshift.count_not_number")) from None
            if not 1 <= n <= MAX_PER_PROMPT:
                raise NachtschichtError(422, msg("nightshift.per_prompt_range", max=str(MAX_PER_PROMPT)))
            prompts.append({"prompt": text, "anzahl": n})
        if not prompts:
            raise NachtschichtError(422, msg("nightshift.prompt_needed"))
        if len(prompts) > MAX_PROMPTS:
            raise NachtschichtError(422, msg("nightshift.too_many_prompts", max=str(MAX_PROMPTS)))
        total = sum(p["anzahl"] for p in prompts)
        if total > MAX_DRAFTS:
            raise NachtschichtError(422, msg("nightshift.too_many_drafts", max=str(MAX_DRAFTS), total=str(total)))
        fmt = str(data.get("format") or self.studio.einstellungen.get("standardformat") or "quer")
        if fmt not in FORMATS:
            raise NachtschichtError(422, msg("nightshift.unknown_format"))
        finals = data.get("finals", MAX_FINALS)
        if not isinstance(finals, int) or not 0 <= finals <= MAX_FINALS:
            raise NachtschichtError(422, msg("nightshift.finals_range", max=str(MAX_FINALS)))
        start = str(data.get("start") or "nacht")
        if start not in START_MODES:
            raise NachtschichtError(422, msg("nightshift.start_modes"))
        return {"prompts": prompts, "format": fmt, "finals": finals, "start": start}

    def estimate(self, drafts: int, finals: int, fmt: str) -> dict[str, Any]:
        """Rough duration in seconds (without waiting for the night or for power)."""
        w, h = SIZES.get(fmt, SIZES["quer"])
        draft_s = float(self.studio.jobs.expected_seconds("entwurf", w, h))
        cool = float(getattr(self.studio.betrieb, "cooldown_seconds", 0.0) or 0.0)
        vision = bool(self.studio.llm.vision)
        rate = (LOAD_SECONDS + drafts * RATE_SECONDS) if vision and finals else 0.0
        seconds = drafts * (draft_s + cool) + rate
        return {"sekunden": round(seconds), "entwurf_sekunden": round(draft_s), "abkuehlen_sekunden": round(cool),
                "bewerten": vision}

    def remaining(self, drafts: int, rate: int, fmt: str) -> int:
        """Remaining duration in seconds from what is still missing (without waiting for night or power)."""
        w, h = SIZES.get(fmt, SIZES["quer"])
        draft_s = float(self.studio.jobs.expected_seconds("entwurf", w, h))
        cool = float(getattr(self.studio.betrieb, "cooldown_seconds", 0.0) or 0.0)
        seconds = drafts * (draft_s + cool) + (LOAD_SECONDS + rate * RATE_SECONDS if rate else 0.0)
        return round(seconds)

    def create(self, data: dict[str, Any], projekt_id: str | None = None) -> dict[str, Any]:
        if self.active() is not None:
            raise NachtschichtError(409, msg("nightshift.exists"))
        fields = self.check(data)
        w, h = SIZES[fields["format"]]
        ns_id = "ns-" + secrets.token_hex(6)
        titel = _line(data.get("titel"), TITLE_MAX) or _line(fields["prompts"][0]["prompt"], 48)
        ns: dict[str, Any] = {
            "id": ns_id,
            "titel": titel,
            **fields,
            "width": w,
            "height": h,
            "projekt_id": projekt_id,
            "phase": PLANNED,
            "hinweis": None,
            "bewertung": {"modus": "qwen" if self.studio.llm.vision else "keine"},
            "entwuerfe": [],
            "final_auftraege": [],
            "created_at": now_iso(),
            "started_at": None,
            "rated_at": None,
            "finished_at": None,
            "gesehen": False,
        }
        jobs = self.studio.jobs
        nummer = 0
        try:
            for pi, p in enumerate(fields["prompts"]):
                group = {"id": "g-" + secrets.token_hex(6), "size": p["anzahl"]}
                for i in range(p["anzahl"]):
                    nummer += 1
                    origin = {"nachtschicht_id": ns_id, **({"projekt_id": projekt_id} if projekt_id else {})}
                    job = jobs.create(prompt=p["prompt"], preset="entwurf", width=w, height=h,
                                      seed=secrets.randbelow(2**32), spaeter=fields["start"],
                                      group={**group, "index": i + 1}, origin=origin)
                    ns["entwuerfe"].append({
                        "nummer": nummer, "prompt_index": pi, "job_id": job["id"], "sheet": job["sheet"],
                        "seed": job["seed"], "state": job["state"], "image_id": None, "error": None,
                        "punkte": None, "grund": None,
                    })
        except JobError as exc:
            # take drafts that were already created out of the queue again
            for d in ns["entwuerfe"]:
                try:
                    jobs.cancel(d["job_id"])
                except JobError:
                    pass
            raise NachtschichtError(exc.status, exc.detail) from exc
        self.store.save(ns)
        self.store.prune()
        self.wake()
        return ns

    # ---- Observe --------------------------------------------------------------------
    def wake(self) -> None:
        self._wake.set()

    def on_job(self, job: dict[str, Any]) -> None:
        ns_id = job.get("nachtschicht_id")
        if not ns_id:
            return
        ns = self.store.get(str(ns_id))
        if ns is None:
            return
        entry = next((d for d in ns["entwuerfe"] + ns.get("final_auftraege", []) if d.get("job_id") == job["id"]), None)
        if entry is None:
            return
        new = {"state": job["state"], "image_id": job.get("image_id"), "error": job.get("error"), "sheet": job.get("sheet")}
        if all(entry.get(k) == v for k, v in new.items()):
            return
        entry.update(new)
        if job["state"] == WAITING and entry in ns["entwuerfe"] and ns["phase"] not in (PLANNED, DRAFTING) \
                and ns["id"] not in self._cancelled:
            self._reopen(ns)
            return
        if ns["phase"] == PLANNED and job["state"] not in (WAITING, CANCELLED):
            ns["phase"] = DRAFTING
            ns["started_at"] = ns.get("started_at") or now_iso()
        self.store.save(ns)
        if job["state"] in TERMINAL_STATES:
            self.wake()

    def _reopen(self, ns: dict[str, Any]) -> None:
        """"Undo" put a cancelled image back into the queue: the night shift waits for it again. Ratings stay."""
        for d in ns["entwuerfe"]:
            d.pop("auswahl", None)
        ns.update(phase=DRAFTING if ns.get("started_at") else PLANNED, hinweis=None, rated_at=None, finished_at=None,
                  gesehen=False, bewertung={"modus": "qwen" if self.studio.llm.vision else "keine"})
        self._save(ns)

    # ---- Steps ------------------------------------------------------------------------
    async def run(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), POLL_SECONDS)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            await self.step()

    async def step(self) -> None:
        ns = self.active()
        if ns is None:
            return
        locked = getattr(self.studio, "update_locked", None)
        if callable(locked) and locked():
            # between `setup --update` and the restart: no new drafts or ratings
            return
        try:
            await self.advance(ns)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the night shift must not disturb the server
            log.exception("Night shift %s: step failed", ns.get("id"))

    def _sync(self, ns: dict[str, Any]) -> None:
        """Take over the state of the jobs (in case an event was missed)."""
        jobs = self.studio.jobs
        for entry in ns["entwuerfe"] + ns.get("final_auftraege", []):
            job = jobs.get(entry["job_id"]) if entry.get("job_id") else None
            if job is None:
                if entry.get("state") not in TERMINAL_STATES:
                    entry.update(state="fehler", error=entry.get("error") or msg("nightshift.job_gone"))
                continue
            entry.update(state=job["state"], image_id=job.get("image_id"), error=job.get("error"), sheet=job.get("sheet"))

    def _save(self, ns: dict[str, Any]) -> None:
        """Save and tell the interface."""
        self.store.save(ns)
        self.studio.bus.publish("nachtschicht", self.summary(ns))

    def _finish(self, ns: dict[str, Any], hinweis: str | None, phase: str = FINISHED) -> None:
        ns.update(phase=phase, finished_at=now_iso(), hinweis=hinweis)
        self._save(ns)

    async def advance(self, ns: dict[str, Any]) -> None:
        self._sync(ns)
        drafts = ns["entwuerfe"]
        if ns["phase"] in (PLANNED, DRAFTING):
            if any(d.get("state") not in (WAITING, CANCELLED, None) for d in drafts) and ns["phase"] == PLANNED:
                ns["phase"] = DRAFTING
                ns["started_at"] = ns.get("started_at") or now_iso()
            if not all(d.get("state") in TERMINAL_STATES for d in drafts):
                self.store.save(ns)
                return
            ready = [d for d in drafts if d.get("image_id")]
            if not ready:
                if all(d.get("state") == CANCELLED for d in drafts):  # one by one or with "Cancel all"
                    self._finish(ns, msg("nightshift.cancelled"), CANCELLED)
                else:
                    self._finish(ns, msg("nightshift.no_draft_ready"))
                return
            if not ns.get("finals"):
                self._finish(ns, None)
                return
            if not self.studio.llm.vision:
                ns["bewertung"] = {"modus": "keine"}
                self._finish(ns, msg("nightshift.no_vision"))
                return
            ns["phase"] = RATING
            self._no_memory_since = None
            self._save(ns)
        if ns["phase"] == RATING:
            if not await self._rate(ns):
                return
            self._pick(ns)
            return
        if ns["phase"] == FINALS:
            if all(f.get("state") in TERMINAL_STATES for f in ns.get("final_auftraege", [])):
                done = sum(1 for f in ns["final_auftraege"] if f.get("state") == DONE)
                failed = len(ns["final_auftraege"]) - done
                self._finish(ns, msg("nightshift.finals_failed.one" if failed == 1 else "nightshift.finals_failed.other",
                                     count=str(failed)) if failed else None)
            else:
                self.store.save(ns)

    def _rate_gate(self) -> str | None:
        """Why Qwen may not rate yet (policy, pause, power, cool-down, your jobs, engine check, memory)."""
        studio = self.studio
        gate = self._other_gate()
        low = None if gate else self._memory_gate()
        if low and studio.workbench.holder is not None and not studio.llm.loaded:
            gate, low = msg("nightshift.gate.own_jobs"), None  # a clip or a song has the memory and gives it back
        if low is None:
            self._no_memory_since = None
        elif self._no_memory_since is None:
            self._no_memory_since = studio.betrieb.clock()
        return gate or low

    def _other_gate(self) -> str | None:
        studio = self.studio
        if not enterprise.tool_allowed("image"):
            return msg(enterprise.denied())
        if studio.jobs.user_paused:  # also after a restore (backup._adapt)
            return msg("nightshift.gate.paused")
        blocked = studio._load_gate()
        if blocked:
            return blocked
        waiting_own = any(not j.get("spaeter") for j in studio.jobs.waiting())
        gate = studio.betrieb.later_gate("netzteil", others_waiting=waiting_own)
        if gate is None:
            return None
        kind, _text = gate
        if kind == "abkuehlen":
            return msg("nightshift.gate.cooldown")
        if waiting_own:
            return msg("nightshift.gate.own_jobs")
        return msg("nightshift.gate.power")

    def _memory_gate(self) -> str | None:
        """Load the chat model unattended only if enough is free for it, by the same measure as while somebody types.

        Measured afresh; the image engine ended with the last picture, so its memory is free. What goes before
        the chat model loads counts too: its own text mode and the small models (Studio._free_before_qwen)."""
        studio, betrieb, llm = self.studio, self.studio.betrieb, self.studio.llm
        if not llm.guest_id and llm.fits(vision=True):
            return None
        if betrieb.memory_reader is None:
            return None
        try:
            betrieb.memory = betrieb.memory_reader()
        except Exception:  # noqa: BLE001 - do not block without a measurement
            return None
        if betrieb.memory.get("pressure") == "kritisch":
            return msg("nightshift.gate.memory_critical")
        free = betrieb.memory.get("available")
        if free is None:
            return None
        size, need = studio.chat_memory()
        if llm.loaded and not llm.guest_id:
            free += size
        small = (studio.helper, studio.diktat, studio.seher, studio.einbettung)
        free += sum(studio._memory_need(service) for service in small if service.loaded)
        return msg("nightshift.gate.memory_low") if free < need else None

    def _no_memory(self, ns: dict[str, Any]) -> str | None:
        """What the overview says once the memory was missing for too long, so that a night shift always ends."""
        since, betrieb = self._no_memory_since, self.studio.betrieb
        if since is None or betrieb.clock() - since < betrieb.memory_wait_max:
            return None
        rated = sum(isinstance(d.get("punkte"), int) for d in ns["entwuerfe"])
        return msg("nightshift.no_memory_rest" if rated else "nightshift.no_memory", count=str(rated),
                   minutes=str(round(betrieb.memory_wait_max / 60)),
                   needed=f"{math.ceil(self.studio.chat_memory()[1] / 1024**3)} GB")

    async def _rate(self, ns: dict[str, Any]) -> bool:
        """Rate all finished drafts that have no rating yet. True when done."""
        ns_id = ns["id"]
        todo = [i for i, d in enumerate(ns["entwuerfe"])
                if d.get("image_id") and d.get("punkte") is None and not d.get("bewertung_fehler")]
        for i in todo:
            if ns_id in self._cancelled:
                return False
            gate = self._rate_gate()
            if gate and (reason := self._no_memory(ns)):
                self._pick(ns, reason)
                return False
            if ns.get("hinweis") != gate:
                ns["hinweis"] = gate
                self._save(ns)
            if gate:
                return False
            d = ns["entwuerfe"][i]  # `ns` was read again after the picture before
            image = self.studio.images.get(d["image_id"])
            path = self.studio.images.media_path(image["file"]) if image and image.get("file") else None
            if path is None or not path.is_file():
                d.update(bewertung_fehler=msg("nightshift.image_gone"))
                self._save(ns)
                continue
            index = d["prompt_index"]
            prompt = ns["prompts"][index]["prompt"] if 0 <= index < len(ns["prompts"]) else ""
            answer = await self._ask(ns_id, rate_messages(prompt, str(path)))
            if ns_id in self._cancelled:
                return False
            fresh = self.store.get(ns_id)
            if fresh is None or fresh.get("phase") != RATING:
                return False
            ns.clear()
            ns.update(fresh)
            entry = ns["entwuerfe"][i]
            if answer is None:
                entry.update(bewertung_fehler=msg("nightshift.rate_failed"))
            else:
                score, grund = parse_rating(answer)
                if score is None:
                    entry.update(bewertung_fehler=msg("nightshift.no_score"), grund=grund or None)
                else:
                    entry.update(punkte=score, grund=grund or None)
            self._save(ns)
        ns["rated_at"] = now_iso()
        return True

    async def _ask(self, ns_id: str, messages: list[dict[str, Any]]) -> str | None:
        """One rating run with Qwen3.6 in image mode. None on error or stop."""
        result: dict[str, Any] = {}

        def done(answer: str, stats: dict[str, Any]) -> None:
            result["answer"] = answer

        run = self.studio.assistant.start_bewertung(messages, done, max_tokens=RATE_MAX_TOKENS)
        self.rating[ns_id] = run
        try:
            task = getattr(run, "task", None)
            if task is not None:
                await asyncio.shield(task)
        except asyncio.CancelledError:
            run.request_stop()
            raise
        except Exception:  # noqa: BLE001
            log.exception("Rating failed")
        finally:
            self.rating.pop(ns_id, None)
        return result.get("answer")

    def _pick(self, ns: dict[str, Any], reason: str | None = None) -> None:
        """Mark the best images. They are finished already: nothing is rendered again. `reason`: why ratings are missing."""
        rated = [d for d in ns["entwuerfe"] if isinstance(d.get("punkte"), int)]
        if not rated:
            ns["bewertung"] = {"modus": "fehler"}
            self._finish(ns, reason or msg("nightshift.rating_failed"))
            return
        chosen = pick_finals(ns["entwuerfe"], int(ns.get("finals") or 0))
        for d in chosen:
            d["auswahl"] = True
        self._finish(ns, reason or (None if chosen else msg("nightshift.no_good_draft", min=str(MIN_FINAL_SCORE))))

    # ---- Control ----------------------------------------------------------------------
    def cancel(self, ns_id: str) -> dict[str, Any]:
        ns = self.store.get(ns_id)
        if ns is None:
            raise NachtschichtError(404, msg("nightshift.not_found"))
        if ns.get("phase") not in ACTIVE_PHASES:
            raise NachtschichtError(409, msg("nightshift.already_finished"))
        self._cancelled.add(ns_id)
        run = self.rating.get(ns_id)
        if run is not None:
            run.request_stop()
        for entry in ns["entwuerfe"] + ns.get("final_auftraege", []):
            job = self.studio.jobs.get(entry["job_id"]) if entry.get("job_id") else None
            if job is not None and job["state"] not in TERMINAL_STATES:
                try:
                    self.studio.jobs.cancel(job["id"])
                except JobError:
                    pass
        fresh = self.store.get(ns_id) or ns
        fresh.update(phase=CANCELLED, finished_at=now_iso(), hinweis=msg("nightshift.cancelled"))
        self._sync(fresh)
        self.store.save(fresh)
        self.studio.bus.publish("nachtschicht", self.summary(fresh))
        return fresh

    def start_now(self, ns_id: str) -> dict[str, Any]:
        """Do not wait for the night: set waiting drafts to "Render later · on power"."""
        ns = self.store.get(ns_id)
        if ns is None:
            raise NachtschichtError(404, msg("nightshift.not_found"))
        if ns.get("phase") not in (PLANNED, DRAFTING):
            raise NachtschichtError(409, msg("nightshift.drafts_done"))
        for d in ns["entwuerfe"]:
            job = self.studio.jobs.get(d["job_id"]) if d.get("job_id") else None
            if job is not None and job["state"] == WAITING and job.get("spaeter") != "netzteil":
                try:
                    self.studio.jobs.set_later(job["id"], "netzteil")
                except JobError:
                    pass
        ns["start"] = "netzteil"
        self.store.save(ns)
        self.wake()
        return ns

    def recover(self) -> None:
        """At start: a rating that was running at shutdown continues at the next step."""
        self._cancelled.clear()
        self.wake()

    # ---- View -------------------------------------------------------------------------
    def _hold(self, ns: dict[str, Any]) -> str | None:
        """Why it does not continue right now (text of the first waiting job)."""
        if ns.get("hinweis"):
            return ns["hinweis"]
        if ns.get("phase") not in (PLANNED, DRAFTING, FINALS):
            return None
        entries = ns["entwuerfe"] if ns["phase"] != FINALS else ns.get("final_auftraege", [])
        for entry in entries:
            job = self.studio.jobs.get(entry["job_id"]) if entry.get("job_id") else None
            if job is not None and job["state"] in ACTIVE_STATES:
                return None
        for entry in entries:
            job = self.studio.jobs.get(entry["job_id"]) if entry.get("job_id") else None
            if job is not None and job["state"] == WAITING and job.get("hold"):
                return str(job["hold"])
        return None

    def view(self, ns: dict[str, Any]) -> dict[str, Any]:
        images = self.studio.images
        jobs = self.studio.jobs
        out = {k: v for k, v in ns.items() if k not in ("entwuerfe", "final_auftraege")}
        drafts = []
        for d in ns["entwuerfe"]:
            item = dict(d)
            job = jobs.get(d["job_id"]) if d.get("job_id") else None
            if job is not None:
                item.update(state=job["state"], image_id=job.get("image_id") or d.get("image_id"))
            img = images.get(item["image_id"]) if item.get("image_id") else None
            item["image"] = images.decorate(img) if img else None
            if item.get("image_id") and img is None and item.get("state") == DONE:
                item["state"] = "weg"
            drafts.append(item)
        finals = []
        for f in ns.get("final_auftraege", []):
            item = dict(f)
            job = jobs.get(f["job_id"]) if f.get("job_id") else None
            if job is not None:
                item.update(state=job["state"], image_id=job.get("image_id") or f.get("image_id"))
            img = images.get(item["image_id"]) if item.get("image_id") else None
            item["image"] = images.decorate(img) if img else None
            src = next((x for x in drafts if x["nummer"] == f.get("nummer")), None)
            item["punkte"] = src.get("punkte") if src else None
            item["grund"] = src.get("grund") if src else None
            item["prompt_index"] = src.get("prompt_index") if src else None
            finals.append(item)
        out["entwuerfe"] = drafts
        out["finals_auftraege"] = finals
        out["zahlen"] = self._counts(drafts, finals)
        out["hinweis"] = self._hold(ns)
        out["bewertet_laeuft"] = ns["id"] in self.rating
        out["min_punkte"] = MIN_FINAL_SCORE
        if ns.get("phase") in ACTIVE_PHASES:
            left_drafts = sum(1 for d in drafts if d.get("state") not in TERMINAL_STATES)
            left_rate = sum(1 for d in drafts if d.get("image_id") and d.get("punkte") is None
                            and not d.get("bewertung_fehler")) if ns.get("phase") != FINALS else 0
            out["restdauer_sekunden"] = self.remaining(left_drafts, left_rate, str(ns.get("format")))
        else:
            out["restdauer_sekunden"] = 0
        return out

    @staticmethod
    def _counts(drafts: list[dict[str, Any]], finals: list[dict[str, Any]]) -> dict[str, int]:
        return {
            "entwuerfe": len(drafts),
            "fertig": sum(1 for d in drafts if d.get("image")),
            "laufend": sum(1 for d in drafts if d.get("state") in ACTIVE_STATES),
            "fehler": sum(1 for d in drafts if d.get("state") == "fehler"),
            "bewertet": sum(1 for d in drafts if isinstance(d.get("punkte"), int)),
            "auswahl": sum(1 for d in drafts if d.get("auswahl")),
            "finals": len(finals),
            "finals_fertig": sum(1 for f in finals if f.get("image")),
        }

    def summary(self, ns: dict[str, Any]) -> dict[str, Any]:
        view = self.view(ns)
        # Old night shifts rendered their picks once more; now the best-rated image is the cover
        cover = next((f["image"] for f in view["finals_auftraege"] if f.get("image")), None)
        if cover is None:
            best = sorted((d for d in view["entwuerfe"] if d.get("image")),
                          key=lambda d: (-(d.get("punkte") or 0), d["nummer"]))
            cover = best[0]["image"] if best else None
        return {
            "id": ns["id"],
            "titel": ns.get("titel"),
            "phase": ns.get("phase"),
            "start": ns.get("start"),
            "zahlen": view["zahlen"],
            "hinweis": view["hinweis"],
            "gesehen": bool(ns.get("gesehen")),
            "cover": cover.get("thumb_url") if cover else None,
            "projekt_id": ns.get("projekt_id"),
            "created_at": ns.get("created_at"),
            "finished_at": ns.get("finished_at"),
        }


# ---- API --------------------------------------------------------------------------
class PromptIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=PROMPT_MAX + 200)
    anzahl: StrictInt | None = None


class NachtschichtIn(BaseModel):
    prompts: list[PromptIn] = Field(min_length=1, max_length=MAX_PROMPTS + 4)
    je_prompt: StrictInt | None = None
    format: str | None = Field(default=None, max_length=20)
    finals: StrictInt = MAX_FINALS
    start: str = Field(default="nacht", max_length=10)
    titel: str | None = Field(default=None, max_length=200)
    projekt_id: str | None = Field(default=None, max_length=20)


class NachtschichtPatchIn(BaseModel):
    gesehen: StrictBool | None = None


def register(app: FastAPI, studio: "Studio", get_project: Callable[[str | None], str | None]) -> None:
    ns_api: Nachtschicht = studio.nachtschicht

    @app.exception_handler(NachtschichtError)
    async def ns_error(_request, exc: NachtschichtError):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status)

    def get_or_404(ns_id: str) -> dict[str, Any]:
        ns = ns_api.store.get(ns_id)
        if ns is None:
            raise HTTPException(404, msg("nightshift.not_found"))
        return ns

    @app.get("/api/nachtschicht")
    async def list_nachtschichten():
        items = await asyncio.to_thread(ns_api.store.list)
        return {"nachtschichten": [ns_api.summary(n) for n in items],
                "aktiv": next((n["id"] for n in items if n.get("phase") in ACTIVE_PHASES), None)}

    @app.get("/api/nachtschicht/schaetzung")
    async def estimate_nachtschicht(
        entwuerfe: int = Query(default=24, ge=1, le=MAX_DRAFTS),
        finals: int = Query(default=MAX_FINALS, ge=0, le=MAX_FINALS),
        format: str = Query(default="quer", max_length=20),
    ):
        if format not in FORMATS:
            raise HTTPException(422, msg("nightshift.unknown_format"))
        return ns_api.estimate(entwuerfe, finals, format)

    @app.post("/api/nachtschicht", status_code=201)
    async def create_nachtschicht(body: NachtschichtIn):
        projekt_id = get_project(body.projekt_id)
        data = body.model_dump()
        data["prompts"] = [p.model_dump(exclude_none=True) for p in body.prompts]
        ns = ns_api.create(data, projekt_id=projekt_id)
        studio.bus.publish("nachtschicht", ns_api.summary(ns))
        return ns_api.view(ns)

    @app.get("/api/nachtschicht/{ns_id}")
    async def get_nachtschicht(ns_id: str):
        return ns_api.view(get_or_404(ns_id))

    @app.patch("/api/nachtschicht/{ns_id}")
    async def patch_nachtschicht(ns_id: str, body: NachtschichtPatchIn):
        ns = get_or_404(ns_id)
        if body.gesehen is not None:
            ns["gesehen"] = body.gesehen
            ns_api.store.save(ns)
            studio.bus.publish("nachtschicht", ns_api.summary(ns))
        return ns_api.view(ns)

    @app.post("/api/nachtschicht/{ns_id}/abbrechen")
    async def cancel_nachtschicht(ns_id: str):
        get_or_404(ns_id)
        return ns_api.view(ns_api.cancel(ns_id))

    @app.post("/api/nachtschicht/{ns_id}/jetzt")
    async def start_nachtschicht_now(ns_id: str):
        get_or_404(ns_id)
        ns = ns_api.start_now(ns_id)
        studio.bus.publish("nachtschicht", ns_api.summary(ns))
        return ns_api.view(ns)

    @app.delete("/api/nachtschicht/{ns_id}", status_code=204)
    async def delete_nachtschicht(ns_id: str):
        ns = get_or_404(ns_id)
        if ns.get("phase") in ACTIVE_PHASES:
            raise HTTPException(409, msg("nightshift.cancel_first"))
        ns_api.store.delete(ns_id)
        studio.bus.publish("nachtschicht", {"id": ns_id, "geloescht": True})
        return Response(status_code=204)
