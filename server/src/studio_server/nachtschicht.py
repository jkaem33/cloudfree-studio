"""Nachtschicht: viele Entwürfe über Nacht, Qwen bewertet sie, die besten werden Finals.

Ablauf (eine Nachtschicht zur Zeit):
1. **Entwürfe**: Jeder Prompt geht n-mal als Entwurf in die Warteschlange, jeder mit eigenem
   Seed, je Prompt als Gruppe (Kontaktbogen). Die Aufträge laufen als „Später rechnen“:
   `nacht` (ab der Nacht-Stunde aus den Einstellungen bis 7 Uhr) oder `netzteil` (sofort).
   Damit gelten die Betriebsregeln: nur am Netzteil, nach deinen eigenen Aufträgen, mit
   Abkühlpause zwischen zwei Renders, Akku-Pause und Speicherwächter. `caffeinate` läuft
   pro Render (engine.keep_awake).
2. **Bewerten**: Sind alle Entwürfe durch, sieht Qwen3.6 im Bildmodus (mlx-vlm) jeden
   Entwurf einzeln und gibt 1–10 Punkte mit einem Satz Begründung. Auch das nur am Netzteil,
   nach der Abkühlpause und wenn keine eigenen Aufträge warten. Kann Qwen keine Bilder sehen,
   gibt es keine Bewertung und keine automatischen Finals: Die Übersicht sagt das, und du
   suchst morgens selbst aus. Ob Qwens Urteil verlässlich ist, ist nicht gemessen; die
   Übersicht nennt es „Qwens Einschätzung“.
3. **Finals**: Die besten Entwürfe (Standard 3, ab `MIN_FINAL_SCORE` Punkten) werden als
   Verfeinerung (img2img, Stärke 0,55) zu Finals, ebenfalls „Später rechnen · Netzteil“.
   Die Finals verteilen sich zuerst auf deine Prompts (der beste jedes Prompts, dann der
   zweitbeste …), damit nicht drei Varianten desselben Motivs gewinnen.
4. **Übersicht**: Am Morgen zeigt die Seite Zahlen, Finals und alle Entwürfe nach Punkten.
   Studio meldet „Nachtschicht fertig“ (Ereignis `nachtschicht`, Mitteilung am Mac).

Ablage: `daten/nachtschicht/<id>.json` (Ordner 0700, Dateien 0600).
API siehe `register`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt

from .engine import SIZES
from .jobs import ACTIVE_STATES, DONE, TERMINAL_STATES, WAITING, JobError
from .llm import TEXT_MEMORY_BYTES, VISION_MEMORY_NEEDED_BYTES
from .storage import now_iso, read_json, unique_target, write_json

if TYPE_CHECKING:  # pragma: no cover
    from .app import Studio

log = logging.getLogger("studio.nachtschicht")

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
# Formate wie im Bildmodus (Schlüssel aus engine.SIZES)
FORMATS = tuple(SIZES)
# Unter so vielen Punkten wird kein Entwurf zum Final
MIN_FINAL_SCORE = 5
# Schätzwerte für die Dauer (LABOR.md: Verfeinern ~70 s; Bewerten im Bildmodus)
FINAL_SECONDS = 75.0
RATE_SECONDS = 20.0
LOAD_SECONDS = 30.0
POLL_SECONDS = 30.0
RATE_MAX_TOKENS = 300

# Phasen
PLANNED = "geplant"
DRAFTING = "entwuerfe"
RATING = "bewerten"
FINALS = "finals"
FINISHED = "fertig"
CANCELLED = "abgebrochen"
ACTIVE_PHASES = (PLANNED, DRAFTING, RATING, FINALS)

RATE_SYSTEM = (
    "Du bewertest Entwürfe des Bildmodells Qwen Image 2.1, damit am Morgen nur die besten als "
    "Final gerechnet werden. Prüfe: Passt das Bild zum Prompt? Ist Schrift im Bild genau so "
    "geschrieben wie im Prompt? Gibt es Bildfehler (Hände, Gesichter, verbogene Linien, doppelte "
    "Dinge)? Wie gut sind Bildaufbau und Licht? Antworte ausschließlich mit einem JSON-Objekt, "
    'ohne Markdown, in genau dieser Form: {"punkte": 7, "grund": "ein kurzer deutscher Satz"}. '
    "punkte ist eine ganze Zahl von 1 (unbrauchbar) bis 10 (perfekt). Sei streng: 8 und mehr nur "
    "für Bilder ohne sichtbaren Fehler."
)


class NachtschichtError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _line(text: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def rate_messages(prompt: str, image_path: str) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": RATE_SYSTEM},
        {"role": "user", "content": f"Prompt des Entwurfs:\n{prompt}\n\nBewerte diesen Entwurf.", "images": [image_path]},
    ]


def parse_rating(text: str) -> tuple[int | None, str]:
    """Qwens Antwort lesen: (Punkte 1–10 oder None, Begründung)."""
    raw = (text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```\s*$", "", raw)
    data: Any = None
    a, b = raw.find("{"), raw.rfind("}")
    if 0 <= a < b:
        try:
            data = json.loads(raw[a : b + 1])
        except ValueError:
            data = None
    score: Any = None
    grund = ""
    if isinstance(data, dict):
        score = data.get("punkte", data.get("score"))
        grund = _line(data.get("grund") or data.get("reason"), 240)
    if score is None:
        m = (re.search(r"(\d{1,2})(?:[.,]\d)?\s*(?:/\s*10\b|von 10\b)", raw, re.IGNORECASE)
             or re.search(r"punkte\W{0,4}(\d{1,2})\b", raw, re.IGNORECASE)
             or re.match(r"\s*(\d{1,2})\b", raw))
        score = m.group(1) if m else None
        if not grund:
            grund = _line(re.sub(r"[{}\"]", "", raw), 240)
    try:
        value = int(round(float(str(score).replace(",", "."))))
    except (TypeError, ValueError):
        return None, grund
    if not 1 <= value <= 10:
        return None, grund
    return value, grund


def pick_finals(drafts: list[dict[str, Any]], count: int, min_score: int = MIN_FINAL_SCORE) -> list[dict[str, Any]]:
    """Die besten Entwürfe, zuerst verteilt auf die Prompts (Bester jedes Prompts, dann Zweitbester …)."""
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
        data = read_json(path)
        if not isinstance(data, dict) or data.get("id") != ns_id or not isinstance(data.get("entwuerfe"), list):
            return None
        return data

    def list(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        out = [ns for ns in (self.get(p.stem) for p in self.root.glob("ns-*.json")) if ns is not None]
        out.sort(key=lambda n: n.get("created_at") or "", reverse=True)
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
        """Nur die neuesten `KEEP` beendeten Nachtschichten behalten (ältere in den Papierkorb)."""
        done = [n for n in self.list() if n.get("phase") not in ACTIVE_PHASES]
        for ns in done[KEEP:]:
            self.delete(ns["id"])


class Nachtschicht:
    def __init__(self, studio: "Studio") -> None:
        self.studio = studio
        self.store = NachtschichtStore(studio.settings.daten_dir / "nachtschicht")
        self._wake = asyncio.Event()
        # Nachtschicht -> laufende Bewertung (Qwen-Lauf), zum Stoppen beim Abbrechen
        self.rating: dict[str, Any] = {}
        self._cancelled: set[str] = set()
        studio.jobs.watchers.append(self.on_job)

    # ---- Anlegen -----------------------------------------------------------------
    def active(self) -> dict[str, Any] | None:
        return next((n for n in self.store.list() if n.get("phase") in ACTIVE_PHASES), None)

    def check(self, data: dict[str, Any]) -> dict[str, Any]:
        prompts_in = data.get("prompts")
        if not isinstance(prompts_in, list):
            raise NachtschichtError(422, "Die Prompts fehlen.")
        prompts = []
        for item in prompts_in:
            text = _line(item.get("prompt") if isinstance(item, dict) else item, PROMPT_MAX)
            if not text:
                continue
            n = item.get("anzahl", data.get("je_prompt")) if isinstance(item, dict) else data.get("je_prompt")
            try:
                n = int(n if n is not None else DEFAULT_PER_PROMPT)
            except (TypeError, ValueError):
                raise NachtschichtError(422, "Die Zahl der Entwürfe ist keine Zahl.") from None
            if not 1 <= n <= MAX_PER_PROMPT:
                raise NachtschichtError(422, f"Je Prompt 1 bis {MAX_PER_PROMPT} Entwürfe.")
            prompts.append({"prompt": text, "anzahl": n})
        if not prompts:
            raise NachtschichtError(422, "Schreib mindestens einen Prompt auf.")
        if len(prompts) > MAX_PROMPTS:
            raise NachtschichtError(422, f"Höchstens {MAX_PROMPTS} Prompts pro Nachtschicht.")
        total = sum(p["anzahl"] for p in prompts)
        if total > MAX_DRAFTS:
            raise NachtschichtError(422, f"Höchstens {MAX_DRAFTS} Entwürfe pro Nacht (jetzt {total}).")
        fmt = str(data.get("format") or self.studio.einstellungen.get("standardformat") or "quer")
        if fmt not in FORMATS:
            raise NachtschichtError(422, "Unbekanntes Format.")
        finals = data.get("finals", MAX_FINALS)
        if not isinstance(finals, int) or not 0 <= finals <= MAX_FINALS:
            raise NachtschichtError(422, f"Finals am Morgen: 0 bis {MAX_FINALS}.")
        start = str(data.get("start") or "nacht")
        if start not in START_MODES:
            raise NachtschichtError(422, "Start: erlaubt sind „nacht“ und „netzteil“.")
        return {"prompts": prompts, "format": fmt, "finals": finals, "start": start}

    def estimate(self, drafts: int, finals: int, fmt: str) -> dict[str, Any]:
        """Grobe Dauer in Sekunden (ohne Warten auf die Nacht oder das Netzteil)."""
        w, h = SIZES.get(fmt, SIZES["quer"])
        draft_s = float(self.studio.jobs.expected_seconds("entwurf", w, h))
        cool = float(getattr(self.studio.betrieb, "cooldown_seconds", 0.0) or 0.0)
        vision = bool(self.studio.llm.vision)
        rate = (LOAD_SECONDS + drafts * RATE_SECONDS) if vision and finals else 0.0
        final = finals * (FINAL_SECONDS + cool) if vision else 0.0
        seconds = drafts * (draft_s + cool) + rate + final
        return {"sekunden": round(seconds), "entwurf_sekunden": round(draft_s), "abkuehlen_sekunden": round(cool),
                "bewerten": vision}

    def remaining(self, drafts: int, rate: int, finals: int, fmt: str) -> int:
        """Restdauer in Sekunden aus dem, was noch fehlt (ohne Warten auf Nacht oder Netzteil)."""
        w, h = SIZES.get(fmt, SIZES["quer"])
        draft_s = float(self.studio.jobs.expected_seconds("entwurf", w, h))
        cool = float(getattr(self.studio.betrieb, "cooldown_seconds", 0.0) or 0.0)
        seconds = drafts * (draft_s + cool) + (LOAD_SECONDS + rate * RATE_SECONDS if rate else 0.0)
        seconds += finals * (FINAL_SECONDS + cool)
        return round(seconds)

    def create(self, data: dict[str, Any], projekt_id: str | None = None) -> dict[str, Any]:
        if self.active() is not None:
            raise NachtschichtError(409, "Es gibt schon eine Nachtschicht. Brich sie ab oder warte, bis sie fertig ist.")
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
            # schon angelegte Entwürfe wieder aus der Schlange nehmen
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

    # ---- Beobachten -----------------------------------------------------------------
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
        if ns["phase"] == PLANNED and job["state"] not in (WAITING,):
            ns["phase"] = DRAFTING
            ns["started_at"] = ns.get("started_at") or now_iso()
        self.store.save(ns)
        if job["state"] in TERMINAL_STATES:
            self.wake()

    # ---- Ablauf -----------------------------------------------------------------------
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
        try:
            await self.advance(ns)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - die Nachtschicht darf den Server nicht stören
            log.exception("Nachtschicht %s: Schritt fehlgeschlagen", ns.get("id"))

    def _sync(self, ns: dict[str, Any]) -> None:
        """Stand der Aufträge übernehmen (falls ein Ereignis verpasst wurde)."""
        jobs = self.studio.jobs
        for entry in ns["entwuerfe"] + ns.get("final_auftraege", []):
            job = jobs.get(entry["job_id"]) if entry.get("job_id") else None
            if job is None:
                if entry.get("state") not in TERMINAL_STATES:
                    entry.update(state="fehler", error=entry.get("error") or "Der Auftrag ist verschwunden.")
                continue
            entry.update(state=job["state"], image_id=job.get("image_id"), error=job.get("error"), sheet=job.get("sheet"))

    def _finish(self, ns: dict[str, Any], hinweis: str | None) -> None:
        ns.update(phase=FINISHED, finished_at=now_iso(), hinweis=hinweis)
        self.store.save(ns)
        self.studio.bus.publish("nachtschicht", self.summary(ns))

    async def advance(self, ns: dict[str, Any]) -> None:
        self._sync(ns)
        drafts = ns["entwuerfe"]
        if ns["phase"] in (PLANNED, DRAFTING):
            if any(d.get("state") not in (WAITING, None) for d in drafts) and ns["phase"] == PLANNED:
                ns["phase"] = DRAFTING
                ns["started_at"] = ns.get("started_at") or now_iso()
            if not all(d.get("state") in TERMINAL_STATES for d in drafts):
                self.store.save(ns)
                return
            ready = [d for d in drafts if d.get("image_id")]
            if not ready:
                self._finish(ns, "Keiner der Entwürfe ist fertig geworden. Was schiefging, steht bei den Aufträgen.")
                return
            if not ns.get("finals"):
                self._finish(ns, None)
                return
            if not self.studio.llm.vision:
                ns["bewertung"] = {"modus": "keine"}
                self._finish(ns, "Qwen kann hier keine Bilder ansehen (Bild-Teil des Modells oder mlx-vlm fehlt). "
                                 "Darum gibt es keine Bewertung und keine Finals: Such dir die besten Entwürfe selbst aus.")
                return
            ns["phase"] = RATING
            self.store.save(ns)
            self.studio.bus.publish("nachtschicht", self.summary(ns))
        if ns["phase"] == RATING:
            if not await self._rate(ns):
                return
            self._order_finals(ns)
        if ns["phase"] == FINALS:
            if all(f.get("state") in TERMINAL_STATES for f in ns.get("final_auftraege", [])):
                done = sum(1 for f in ns["final_auftraege"] if f.get("state") == DONE)
                failed = len(ns["final_auftraege"]) - done
                self._finish(ns, f"{failed} Final{'s' if failed != 1 else ''} ließ{'en' if failed != 1 else ''} sich nicht rechnen."
                             if failed else None)
            else:
                self.store.save(ns)

    def _rate_gate(self) -> str | None:
        """Warum Qwen jetzt noch nicht bewerten darf (Netzteil, Abkühlen, deine Aufträge, Engine-Prüfung, Speicher)."""
        studio = self.studio
        blocked = studio._load_gate()
        if blocked:
            return blocked
        waiting_own = any(not j.get("spaeter") for j in studio.jobs.waiting())
        gate = studio.betrieb.later_gate("netzteil", others_waiting=waiting_own)
        if gate is None:
            return self._memory_gate()
        kind, _text = gate
        if kind == "abkuehlen":
            return "Abkühlpause nach dem letzten Entwurf, dann bewertet Qwen."
        if waiting_own:
            return "Qwen bewertet, sobald deine eigenen Aufträge fertig sind."
        return "Wartet aufs Netzteil, dann bewertet Qwen die Entwürfe."

    def _memory_gate(self) -> str | None:
        """Unbeaufsichtigt Qwen im Bildmodus laden (~23 GB) nur, wenn genug frei ist.

        Frisch gemessen; steckt Qwen schon im Bildmodus, braucht es nichts mehr. Ein
        geladener Text-Qwen wird vorher entladen, sein Speicher zählt also mit."""
        betrieb = self.studio.betrieb
        llm = self.studio.llm
        if llm.loaded and llm.mode == "vision":
            return None
        if betrieb.memory_reader is None:
            return None
        try:
            betrieb.memory = betrieb.memory_reader()
        except Exception:  # noqa: BLE001 - ohne Messung nicht blockieren
            return None
        if betrieb.memory.get("pressure") == "kritisch":
            return "Wartet auf Arbeitsspeicher (Speicherdruck kritisch), dann bewertet Qwen."
        free = betrieb.memory.get("available")
        if free is None:
            return None
        if llm.loaded:
            free += TEXT_MEMORY_BYTES
        if free < VISION_MEMORY_NEEDED_BYTES:
            return "Wartet auf Arbeitsspeicher, dann bewertet Qwen. Schließ andere Apps, wenn es dauert."
        return None

    async def _rate(self, ns: dict[str, Any]) -> bool:
        """Alle fertigen, noch unbewerteten Entwürfe bewerten. True, wenn durch."""
        ns_id = ns["id"]
        todo = [d for d in ns["entwuerfe"] if d.get("image_id") and d.get("punkte") is None and not d.get("bewertung_fehler")]
        for d in todo:
            if ns_id in self._cancelled:
                return False
            gate = self._rate_gate()
            if gate:
                if ns.get("hinweis") != gate:
                    ns["hinweis"] = gate
                    self.store.save(ns)
                    self.studio.bus.publish("nachtschicht", self.summary(ns))
                return False
            image = self.studio.images.get(d["image_id"])
            path = self.studio.images.media_path(image["file"]) if image and image.get("file") else None
            if path is None or not path.is_file():
                d.update(bewertung_fehler="Das Bild liegt nicht mehr in der Galerie.")
                self.store.save(ns)
                continue
            if ns.get("hinweis"):
                ns["hinweis"] = None
            prompt = ns["prompts"][int(d.get("prompt_index") or 0)]["prompt"]
            answer = await self._ask(ns_id, rate_messages(prompt, str(path)))
            if ns_id in self._cancelled:
                return False
            fresh = self.store.get(ns_id)
            if fresh is None or fresh.get("phase") != RATING:
                return False
            ns.clear()
            ns.update(fresh)
            entry = next(x for x in ns["entwuerfe"] if x["job_id"] == d["job_id"])
            if answer is None:
                entry.update(bewertung_fehler="Qwen konnte diesen Entwurf nicht bewerten.")
            else:
                score, grund = parse_rating(answer)
                if score is None:
                    entry.update(bewertung_fehler="Qwens Antwort enthielt keine Punktzahl.", grund=grund or None)
                else:
                    entry.update(punkte=score, grund=grund or None)
            self.store.save(ns)
            self.studio.bus.publish("nachtschicht", self.summary(ns))
        ns["rated_at"] = now_iso()
        return True

    async def _ask(self, ns_id: str, messages: list[dict[str, Any]]) -> str | None:
        """Ein Bewertungslauf mit Qwen3.6 im Bildmodus. None bei Fehler oder Stopp."""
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
            log.exception("Bewertung fehlgeschlagen")
        finally:
            self.rating.pop(ns_id, None)
        return result.get("answer")

    def _order_finals(self, ns: dict[str, Any]) -> None:
        rated = [d for d in ns["entwuerfe"] if isinstance(d.get("punkte"), int)]
        if not rated:
            ns["bewertung"] = {"modus": "fehler"}
            self._finish(ns, "Qwen konnte die Entwürfe nicht bewerten. Darum gibt es keine Finals: "
                             "Such dir die besten Entwürfe selbst aus.")
            return
        chosen = pick_finals(ns["entwuerfe"], int(ns.get("finals") or 0))
        if not chosen:
            self._finish(ns, f"Kein Entwurf bekam {MIN_FINAL_SCORE} oder mehr Punkte. Darum gibt es keine Finals.")
            return
        finals = []
        for d in chosen:
            try:
                job = self.studio.jobs.promote(d["job_id"], spaeter="netzteil", art="verfeinern",
                                               origin={"nachtschicht_id": ns["id"]})
            except JobError as exc:
                finals.append({"job_id": None, "source_image_id": d.get("image_id"), "nummer": d["nummer"],
                               "state": "fehler", "error": exc.detail, "image_id": None, "sheet": None})
                continue
            d["final"] = True
            finals.append({"job_id": job["id"], "source_image_id": d.get("image_id"), "nummer": d["nummer"],
                           "state": job["state"], "error": None, "image_id": None, "sheet": job["sheet"]})
        ns["final_auftraege"] = finals
        ns["phase"] = FINALS
        ns["hinweis"] = None
        self.store.save(ns)
        self.studio.bus.publish("nachtschicht", self.summary(ns))

    # ---- Steuern ----------------------------------------------------------------------
    def cancel(self, ns_id: str) -> dict[str, Any]:
        ns = self.store.get(ns_id)
        if ns is None:
            raise NachtschichtError(404, "Diese Nachtschicht gibt es nicht (mehr).")
        if ns.get("phase") not in ACTIVE_PHASES:
            raise NachtschichtError(409, "Diese Nachtschicht ist schon beendet.")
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
        fresh.update(phase=CANCELLED, finished_at=now_iso(), hinweis="Du hast die Nachtschicht abgebrochen. "
                     "Fertige Entwürfe bleiben in der Galerie.")
        self._sync(fresh)
        self.store.save(fresh)
        self.studio.bus.publish("nachtschicht", self.summary(fresh))
        return fresh

    def start_now(self, ns_id: str) -> dict[str, Any]:
        """Nicht auf die Nacht warten: wartende Entwürfe auf „Später rechnen · Netzteil“ setzen."""
        ns = self.store.get(ns_id)
        if ns is None:
            raise NachtschichtError(404, "Diese Nachtschicht gibt es nicht (mehr).")
        if ns.get("phase") not in (PLANNED, DRAFTING):
            raise NachtschichtError(409, "Die Entwürfe sind schon durch.")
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
        """Beim Start: Bewertung, die beim Beenden lief, geht beim nächsten Schritt weiter."""
        self._cancelled.clear()
        self.wake()

    # ---- Ansicht ----------------------------------------------------------------------
    def _hold(self, ns: dict[str, Any]) -> str | None:
        """Warum es gerade nicht weitergeht (Text des ersten wartenden Auftrags)."""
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
            left_finals = (int(ns.get("finals") or 0) if ns.get("phase") in (PLANNED, DRAFTING, RATING)
                           else sum(1 for f in finals if f.get("state") not in TERMINAL_STATES))
            out["restdauer_sekunden"] = self.remaining(left_drafts, left_rate, left_finals, str(ns.get("format")))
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
            "finals": len(finals),
            "finals_fertig": sum(1 for f in finals if f.get("image")),
        }

    def summary(self, ns: dict[str, Any]) -> dict[str, Any]:
        view = self.view(ns)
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
            raise HTTPException(404, "Diese Nachtschicht gibt es nicht (mehr).")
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
            raise HTTPException(422, "Unbekanntes Format.")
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
            raise HTTPException(409, "Brich die Nachtschicht zuerst ab.")
        ns_api.store.delete(ns_id)
        studio.bus.publish("nachtschicht", {"id": ns_id, "geloescht": True})
        return Response(status_code=204)
