"""Persisted, explicitly approved text workflows. No commands or external actions."""
import asyncio
import hashlib
import json
import logging
import re
import time
from functools import partial
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from . import i18n
from .knowledge import WissenError
from .storage import load_or_set_aside, write_json

log = logging.getLogger(__name__)

i18n.register({
    "schedule.limit": {"de": "Maximal 20 geplante Abläufe.", "en": "Up to 20 scheduled workflows."},
    "schedule.missing": {"de": "Ablauf nicht gefunden.", "en": "Workflow not found."},
    "schedule.failed": {"de": "Ausführung fehlgeschlagen. Modell und Eingabe prüfen.",
                        "en": "Run failed. Check the model and input."},
    "schedule.damaged": {"de": "Dieser Eintrag ist beschädigt und bleibt aus. Entfern ihn und leg den Ablauf neu an.",
                         "en": "This entry is damaged and stays off. Remove it and create the workflow again."},
    "schedule.interrupted": {"de": "Studio wurde während dieses Laufs beendet.",
                             "en": "Studio was closed during this run."},
})

# A run that Studio was too busy for, or that ended with Studio, starts again after this many
# seconds. After the last one it waits for its regular time.
RETRY_SECONDS = (60, 300, 900)
# Nobody is there to press "Continue": an answer cut at the length limit goes on this often
CONTINUE_ROUNDS = 4
KEPT_RUNS = 5
KEPT_CHARS = 40000


NodeId = Annotated[int, Field(strict=True, ge=1, le=9007199254740991)]


class Node(BaseModel, extra="forbid", strict=True):
    id: NodeId
    parents: list[NodeId] = Field(max_length=15)
    kind: Literal["infer", "unique", "sortLines", "mergeText", "substitute"]
    instruction: str = Field(max_length=4000)
    condition: str = Field(max_length=200)
    invert: bool
    repeat: int = Field(ge=1, le=4)
    retries: int = Field(ge=0, le=2)


class Spec(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    steps: list[Annotated[str, Field(min_length=1, max_length=4000)]] = Field(default_factory=list, max_length=12)
    graph: list[Node] | None = Field(default=None, min_length=1, max_length=16)
    text: str = Field(min_length=1, max_length=50000)
    minutes: Literal[15, 60, 1440, 10080]
    profile: Literal["normal", "praezise", "kreativ"] = "normal"
    knowledge: bool = False
    folders: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(default=None, min_length=1, max_length=20)
    approved: Literal[True]


    @model_validator(mode="after")
    def check_steps(self):
        if bool(self.graph) == bool(self.steps):
            raise ValueError("Choose one workflow")
        seen = set()
        for node in self.graph or []:
            parents = set(node.parents)
            if node.id in seen or len(parents) != len(node.parents) or not parents <= seen:
                raise ValueError("Invalid graph")
            if node.kind == "infer" and not node.instruction.strip():
                raise ValueError("Empty instruction")
            seen.add(node.id)
        return self


def bounded(value):
    if len(value.encode("utf-16-le")) > 200000:
        raise ValueError("Workflow output too long")
    return value


def substitute(template, variables):
    remaining = 100000

    def replace(match):
        nonlocal remaining
        value = variables[match[1]]
        remaining -= len(value)
        if remaining < 0:
            raise ValueError("Workflow output too long")
        return value

    return re.sub(r"\{\{(input|source|iteration|[0-9]+)\}\}", replace, template)


class CutOff(Exception):
    """An answer was still unfinished after CONTINUE_ROUNDS; no later step may use half a text."""

    def __init__(self, text):
        super().__init__("Answer cut off")
        self.text = text


async def complete(infer, instruction, text, profile, run):
    """One step with its whole answer. None: the run was stopped."""
    response = await infer(instruction, text, profile, run)
    for _ in range(CONTINUE_ROUNDS):
        if run.stopped or not response.get("truncated"):
            break
        response = await infer(instruction, text, profile, run, response["text"])
    if run.stopped:
        return None
    if response.get("truncated"):
        raise CutOff(response["text"])
    return response


def with_passages(text, hits):
    """Text plus the found passages, each whole and with its source (web: lib/step.ts withPassages); also their files."""
    room = min(15000, 100000 - len(text))
    parts, used = [text], []
    for hit in hits:
        place = hit.get("zeile") if hit.get("seite") is None else hit["seite"]
        passage = f"{hit.get('rel', '')}{'' if place is None else f' · {place}'}\n{hit['text']}"
        if len(passage) + 1 > room:
            break
        room -= len(passage) + 1
        parts.append(passage)
        used.append(hit.get("rel", ""))
    return "\n".join(parts), used


def kept(history):
    """The newest runs. The last complete result stays even when only failed, cut or empty runs followed."""
    newest = history[:KEPT_RUNS]
    good = next((run for run in history if not any(run.get(key) for key in ("error", "truncated", "empty"))), None)
    return newest if good is None or good in newest else [*newest[:-1], good]


async def execute_graph(spec, source, infer, run, result):
    """Run approved text-only nodes in topological order, with a single local inference slot."""
    values = {}
    consumed = set()
    for node in spec.graph:
        if run.stopped:
            return ""
        consumed.update(node.parents)
        inputs = [values[key] for key in node.parents if values[key] is not None]
        text = bounded("\n".join(inputs) if node.parents else source)
        if (node.parents and not inputs) or (
            node.condition and (node.condition.lower() in text.lower()) == node.invert
        ):
            values[node.id] = None
            continue
        for iteration in range(1, node.repeat + 1):
            if node.kind == "infer":
                for attempt in range(node.retries + 1):
                    if run.stopped:
                        return ""
                    try:
                        response = await infer(node.instruction, text, spec.profile, run)
                        if response is None:
                            return ""
                        text = response["text"]
                        result["model"] = response["model"]
                        break
                    except CutOff:
                        raise  # asking again would only cut it again
                    except Exception:
                        if run.stopped or attempt == node.retries:
                            raise
                        await asyncio.sleep(.3 * (attempt + 1))
            elif node.kind == "substitute":
                text = substitute(node.instruction, {
                    "source": source, "input": text, "iteration": str(iteration),
                    **{str(key): values[key] or "" for key in node.parents},
                })
            elif node.kind in ("unique", "sortLines"):
                lines = text.replace("\r\n", "\n").split("\n")
                text = "\n".join(dict.fromkeys(lines) if node.kind == "unique" else
                                 sorted(lines, key=lambda line: line.encode("utf-16-be")))
            bounded(text)
        values[node.id] = text
    result["empty"] = not any(text is not None for key, text in values.items() if key not in consumed)
    return "\n".join(text for key, text in values.items() if key not in consumed and text is not None)


def checked(row):
    """The row as it is, or a switched-off stand-in that keeps the damaged entry for the person."""
    try:
        Spec.model_validate(row)
        if (isinstance(row["id"], str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", row["id"])
                and isinstance(row["enabled"], bool) and isinstance(row["next"], (int, float))
                and all(isinstance(run["at"], (int, float)) for run in row["history"])):
            return row
    except (ValueError, TypeError, KeyError):
        if isinstance(row, dict) and "damaged" in row and row.get("enabled") is False and isinstance(row.get("id"), str):
            return row  # already a stand-in
    name = row.get("name") if isinstance(row, dict) else None
    # The same entry gets the same id on every read, so its Remove button works
    uid = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()[:32]
    log.warning("Scheduled workflow %s is damaged and stays off", uid)
    return {"id": uid, "name": name[:100] if isinstance(name, str) and name else "?", "steps": [], "text": "",
            "minutes": 60, "profile": "normal", "knowledge": False, "enabled": False, "next": 0, "history": [],
            "damaged": row}


class Run:
    def __init__(self):
        self.stopped = False

    async def is_disconnected(self):
        return self.stopped


class Schedules:
    def __init__(self, studio, infer):
        self.studio = studio
        self.infer = infer
        self.path = studio.settings.data_path("schedules")
        self.active = {}

    def read(self):
        data, aside = load_or_set_aside(self.path, lambda value: isinstance(value, list),
                                        self.studio.settings.broken_dir)
        if aside is not None:
            log.error("The schedules file was damaged and moved to %s", aside.name)
        return [checked(row) for row in data or []]

    def save(self, data):
        write_json(self.path, data, mode=0o600)

    def update(self, uid, action):
        rows = self.read()
        row = next((r for r in rows if r["id"] == uid), None)
        if row is None:
            raise HTTPException(404, i18n.msg("schedule.missing"))
        if "damaged" in row and action != "remove":
            raise HTTPException(409, i18n.msg("schedule.damaged"))
        if uid in self.active:
            self.active[uid].stopped = True
        if action == "remove":
            rows.remove(row)
        else:
            row.pop("started", None)
            row.pop("tries", None)
            row["enabled"] = action == "resume"
            row["next"] = time.time() + row["minutes"] * 60
        self.save(rows)
        return rows

    def waiting(self):
        """Why nothing starts right now, as a stable code the interface translates; None: go."""
        s = self.studio
        if s.update_locked():
            return "update"
        if s.jobs.user_paused:
            return "paused"
        if s.betrieb.power.get("source") == "akku":
            return "battery"
        gate = s.betrieb.queue_gate()
        if gate:
            return {"akku": "battery", "platz": "space", "engine": "check"}.get(gate[0], "busy")
        if s.workbench.holder or s.workbench.waiting or s.llm.busy:
            return "busy"
        return None

    def put_right(self, rows, now):
        """Runs that ended with Studio start again soon; a clock set back must not hold a row for years."""
        changed = False
        for row in rows:
            started = row.get("started")
            if started is not None and row["id"] not in self.active:
                row["history"] = kept([{"at": started, "error": i18n.msg("schedule.interrupted")}, *row["history"]])
                self.postpone(row, now)
                changed = True
            if row["enabled"] and row["next"] > now + row["minutes"] * 60:
                row["next"] = now + row["minutes"] * 60
                changed = True
        return changed

    @staticmethod
    def postpone(row, now):
        """Try again soon, a few times; then at the regular time."""
        row.pop("started", None)
        tries = row.get("tries", 0)
        if tries in range(len(RETRY_SECONDS)):
            row["tries"] = tries + 1
            row["next"] = min(now + RETRY_SECONDS[tries], now + row["minutes"] * 60)
        else:
            row.pop("tries", None)
            row["next"] = now + row["minutes"] * 60

    async def tick(self):
        if not self.path.exists():
            return
        s = self.studio
        rows = self.read()
        now = time.time()
        if self.put_right(rows, now):
            self.save(rows)
        why = self.waiting()
        if why == "battery" and any(r["enabled"] and r["next"] <= now for r in rows):
            # the last reading can be half a minute old, and somebody may just have plugged in the adapter
            await asyncio.to_thread(s.betrieb.refresh)
            rows = self.read()  # the person may have paused or removed one meanwhile
            why = self.waiting()
        if why:
            return
        # the one that waits longest, so that a slow workflow cannot keep the others back
        row = min((r for r in rows if r["enabled"] and r["next"] <= now), key=lambda r: r["next"], default=None)
        if not row:
            return
        spec = Spec.model_validate(row)
        uid = row["id"]
        row["next"] = now + spec.minutes * 60
        row["started"] = now
        self.save(rows)
        run = self.active[uid] = Run()
        result = {"at": now}
        retry = False
        infer = partial(complete, self.infer)
        try:
            text = spec.text
            if spec.knowledge:
                text, result["sources"] = with_passages(text, await s.wissen.search(text[:1000], folder=spec.folders))
            if spec.graph:
                text = await execute_graph(spec, text, infer, run, result)
            for instruction in spec.steps:
                if run.stopped:
                    return
                response = await infer(instruction, text, spec.profile, run)
                if response is None:
                    return
                text = response["text"]
                if not response.get("skipped") or "model" not in result:
                    result["model"] = response["model"]
            result["text"] = text[:KEPT_CHARS]
            result["shortened"] = len(text) > KEPT_CHARS
        except CutOff as exc:
            result["text"] = exc.text[:KEPT_CHARS]
            result["truncated"] = True
        except HTTPException as exc:
            result["error"] = str(exc.detail)[:500]
            # Studio was busy or short of memory: nothing is wrong with the workflow
            retry = exc.status_code in (429, 503)
        except WissenError as exc:
            result["error"] = str(exc.detail)[:500]
            retry = exc.status == 503
        except Exception:
            log.exception("Scheduled workflow failed")
            result["error"] = i18n.msg("schedule.failed")
        finally:
            self.active.pop(uid, None)
        for_update = self.read()
        for item in for_update:
            if item["id"] == uid and item["enabled"] and not run.stopped:
                item["history"] = kept([result, *item["history"]])
                if retry:
                    self.postpone(item, time.time())
                else:
                    item.pop("started", None)
                    item.pop("tries", None)
                    item["next"] = time.time() + spec.minutes * 60
                self.save(for_update)

    async def serve(self):
        while True:
            await asyncio.sleep(15)
            try:
                await self.tick()
            except Exception:
                log.exception("Scheduled workflow unavailable")


def register(app, studio, infer):
    schedules = Schedules(studio, infer)
    path = "/api/workspace/schedules"

    @app.get(path)
    async def listing():
        now = time.time()
        return [dict(row, running=row["id"] in schedules.active,
                     waiting=schedules.waiting() if row["enabled"] and row["next"] <= now else None)
                for row in schedules.read()]

    @app.post(path)
    async def add(body: Spec):
        rows = schedules.read()
        if len(rows) >= 20:
            raise HTTPException(409, i18n.msg("schedule.limit"))
        rows.append(dict(body.model_dump(), id=uuid4().hex, history=[], enabled=True, next=time.time()+body.minutes*60))
        schedules.save(rows)
        return rows

    @app.post(path + "/{uid}/{action}")
    async def change(uid: str, action: Literal["pause", "resume", "remove"]):
        return schedules.update(uid, action)

    return schedules
