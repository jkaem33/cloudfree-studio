"""Persisted, explicitly approved text workflows. No commands or external actions."""
import asyncio
import hashlib
import json
import logging
import re
import time
from functools import partial
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from . import enterprise, i18n
from .documents import DocumentError
from .knowledge import WissenError
from .schedule_files import SETTLE_SECONDS, Inbox, SaveTo, Watch
from .schedule_files import save as save_file
from .schedule_times import missed, moment, upcoming
from .storage import PART_DEPTH, fitting, load_or_set_aside, too_deep, write_json
from .videos import WORKING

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
    "schedule.past": {"de": "Dieser Zeitpunkt ist vorbei. Nimm einen späteren.",
                      "en": "That time is over. Choose a later one."},
    "schedule.over": {"de": "Der Zeitpunkt dieses Ablaufs ist vorbei. Mit „Jetzt ausführen“ läuft er trotzdem.",
                      "en": "The time of this workflow is over. “Run now” still runs it."},
    "schedule.no_files": {"de": "Im Enterprise-Modus liest und schreibt ein Ablauf keine Ordner.",
                          "en": "In Enterprise mode, a workflow reads and writes no folders."},
})

# A run that Studio was too busy for, or that ended with Studio, starts again after this many
# seconds. After the last one it waits for its regular time.
RETRY_SECONDS = (60, 300, 900)
# Behind a long row of pictures or clips Studio is never idle. Who waited this long takes a place in the queue.
TURN_SECONDS = 900
# Nobody is there to press "Continue": an answer cut at the length limit goes on this often
CONTINUE_ROUNDS = 4
KEPT_RUNS = 5
KEPT_FILES = 20  # a watched folder has one run for each file, and they may come together
KEPT_CHARS = 40000
# What a row holds only while it runs, is due by hand or will be tried again
RUN_KEYS = ("manual", "by_hand", "started", "file", "tries", "hand_tries")
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_LAST_MOMENT = 253_402_300_799  # the year 9999: no clock and no page knows a later one
_RUN = {**dict.fromkeys(("text", "model", "error", "file", "saved", "save_error"), str), "sources": [str]}
_RUN_FLAGS = ("by_hand", "file_cut", "truncated", "shortened", "empty")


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
    text: str = Field(max_length=50000)
    # One of the four says when it runs (schedule_times.py); days: 0 is Monday, without them every day
    minutes: Literal[15, 60, 1440, 10080] | None = None
    at: Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")] | None = None
    days: list[Annotated[int, Field(ge=0, le=6)]] | None = Field(default=None, min_length=1, max_length=7)
    once: Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d$")] | None = None
    watch: Watch | None = None
    save: SaveTo | None = None
    notify: bool = False
    profile: Literal["normal", "praezise", "kreativ"] = "normal"
    knowledge: bool = False
    folders: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(default=None, min_length=1, max_length=20)
    approved: Literal[True]


    @model_validator(mode="after")
    def check_steps(self):
        if bool(self.graph) == bool(self.steps):
            raise ValueError("Choose one workflow")
        if sum(map(bool, (self.minutes, self.at, self.once, self.watch))) != 1 or self.days and not self.at:
            raise ValueError("Choose one time")
        if self.once:
            moment(self.once)
        if not self.text and not self.watch:
            raise ValueError("Empty text")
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


def kept(history, count=KEPT_RUNS):
    """The newest runs. The last complete result stays even when only failed, cut or empty runs followed."""
    newest = history[:count]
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


def is_moment(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= _LAST_MOMENT


def sound(row):
    """Every field Studio reads or shows is as Studio writes it. Whatever else a file holds stays there, see `shown`."""
    try:
        Spec.model_validate(row, strict=True)
        return bool(isinstance(row["id"], str) and _ID.fullmatch(row["id"])
                    and isinstance(row["enabled"], bool) and is_moment(row["next"])
                    and is_moment(row.get("manual", 0)) and isinstance(row.get("file", ""), str)
                    and all(type(row.get(key, 0)) is int for key in ("tries", "hand_tries"))
                    and (row.get("started") is None or is_moment(row["started"])) and isinstance(row["history"], list)
                    and all(fitting(run, _RUN) == run and is_moment(run["at"]) and is_moment(run.get("late", 0))
                            for run in row["history"]))
    except (ValueError, TypeError, KeyError):
        return False


def shown(row):
    """A checked row for the page, only with the fields that `sound` looked at."""
    known = {key: row[key] for key in (*Spec.model_fields, "id", "enabled", "next", "manual", "file", "tries", "damaged") if key in row}
    runs = [{**{key: run[key] for key in ("at", "late", *_RUN) if key in run}, **{key: bool(run[key]) for key in _RUN_FLAGS if key in run}}
            for run in row["history"]]
    return {**known, "history": runs}


def at_rest(row):
    """Off, and nothing left of a run: this row starts only after the person switched it on."""
    return {**{key: value for key, value in row.items() if key not in RUN_KEYS}, "enabled": False}


def checked(row):
    """The row as it is, or a switched-off stand-in that keeps the damaged entry for the person."""
    if sound(row):
        return row
    kept, uid = row, None
    name = row.get("name") if isinstance(row, dict) else None
    if isinstance(row, dict) and "damaged" in row and row.get("enabled") is False:
        # Already a stand-in. An older Studio makes one of an entry it does not know (a time of day, a folder)
        kept = row["damaged"]
        if sound(kept):
            return at_rest(kept)
        uid = row["id"] if isinstance(row.get("id"), str) and _ID.fullmatch(row["id"]) else None
    if uid is None:
        # The same entry gets the same id on every read, so its Remove button works
        uid = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()[:32]
        log.warning("Scheduled workflow %s is damaged and stays off", uid)
    if too_deep(kept, PART_DEPTH):  # with the stand-in around it, the file could not be read any more
        kept = json.dumps(kept, ensure_ascii=False)
    return {"id": uid, "name": name[:100] if isinstance(name, str) and name else "?", "steps": [], "text": "",
            "minutes": 60, "profile": "normal", "knowledge": False, "enabled": False, "next": 0, "history": [],
            "damaged": kept}


class Run:
    def __init__(self, foreign=False):
        self.stopped = False
        self.foreign = foreign  # text of files goes along: from a watched folder or from the knowledge

    async def is_disconnected(self):
        return self.stopped


class Schedules:
    def __init__(self, studio, infer):
        self.studio = studio
        self.infer = infer
        self.path = studio.settings.data_path("schedules")
        self.inbox = Inbox(studio.settings.data_path("schedule_files"), studio.wissen.folders)
        self.active = {}
        self.notes = {}  # what the last look into a watched folder said, until the next one
        self.arrivals = {}  # schedule -> {new file that waits in its folder: since when}
        self.ended = None  # when the last run ended, until the queue behind it had its turn
        self.wake = asyncio.Event()

    def read(self):
        data, aside = load_or_set_aside(self.path, lambda value: isinstance(value, list),
                                        self.studio.settings.broken_dir)
        if aside is not None:
            log.error("The schedules file was damaged and moved to %s", aside.name)
        return [checked(row) for row in data or []]

    def save(self, data):
        write_json(self.path, data, mode=0o600)

    def view(self):
        now = time.time()
        folders = self.studio.wissen.folders
        why = self.waiting()
        rows = []
        for row in self.read():
            uid, watch = row["id"], row.get("watch")
            runs = uid in self.active
            due = "manual" in row or row["enabled"] and (row["next"] <= now and (not watch or "file" in row)
                                                         or watch and (uid in self.arrivals or why not in (None, "busy")))
            rows.append(dict(
                shown(row), running=runs, waiting=("next" if self.behind() else None) if runs else why if due else None,
                shown={key: folders.display(Path(row[key]["folder"])) for key in ("watch", "save") if row.get(key)},
                **{"looked": self.inbox.looked.get(uid), "note": self.notes.get(uid)} if watch else {}))
        return rows

    def check_folders(self, uid, spec):
        """May this schedule use its folders? What is in a watched one now is not new."""
        try:
            for target in (spec.watch, spec.save):
                if target:
                    if enterprise.managed():
                        raise WissenError(403, i18n.msg("schedule.no_files"))
                    self.studio.wissen.folders.check(target.folder)
            if spec.watch:
                self.inbox.look(uid, spec.watch.model_dump())
        except WissenError as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    async def add(self, spec):
        uid = uuid4().hex
        if spec.watch or spec.save:
            await asyncio.to_thread(self.check_folders, uid, spec)
        rows = self.read()
        if len(rows) >= 20:
            raise HTTPException(409, i18n.msg("schedule.limit"))
        due = upcoming(spec.model_dump(), time.time())
        if spec.once and due is None:
            raise HTTPException(422, i18n.msg("schedule.past"))
        rows.append(dict(spec.model_dump(), id=uid, history=[], enabled=True, next=due or 0))
        self.save(rows)

    def update(self, uid, action):
        rows = self.read()
        row = next((r for r in rows if r["id"] == uid), None)
        if row is None:
            raise HTTPException(404, i18n.msg("schedule.missing"))
        if "damaged" in row and action != "remove":
            raise HTTPException(409, i18n.msg("schedule.damaged"))
        if action == "run":
            if uid not in self.active and "manual" not in row:
                row["manual"] = time.time()
                self.notes.pop(uid, None)
                self.save(rows)
                self.wake.set()
            return
        due = upcoming(row, time.time())
        if action == "resume" and row.get("once") and due is None:
            raise HTTPException(409, i18n.msg("schedule.over"))
        if uid in self.active:
            self.active[uid].stopped = True
        self.arrivals.pop(uid, None)
        if action == "remove":
            rows.remove(row)
        else:
            hand = row.pop("by_hand", False)
            started = row.pop("started", None) is not None
            for key in RUN_KEYS:
                row.pop(key, None)
            if action == "stop":
                if row.get("once") and started and not hand:
                    row["enabled"] = False
            else:
                row["enabled"] = action == "resume"
                row["next"] = due or 0
        self.save(rows)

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
        if s.workbench.holder or s.workbench.waiting or s.llm.busy or self.active or self.owes():
            return "busy"
        return None

    def behind(self):
        """A run that took its place in the queue still waits for the picture or the part of a clip in front of it."""
        bench = self.studio.workbench
        return bench.turn and bench.holder is not None and bench.holder.kind == "bild"

    def owes(self):
        """After a run, a waiting picture or clip comes before the next schedule: several that are due must not
        keep the queue back. Work that does not begin for so long has another reason, and nobody waits for it."""
        if self.ended is None:
            return False
        s, videos = self.studio, self.studio.videos
        queued = s.jobs.may_start() or any(row["kind"] == "clip" and row["state"] in WORKING for row in videos.rows.values())
        begun = s.workbench.holder is not None and s.workbench.holder.kind == "bild"
        if begun or not queued or not 0 <= time.time() - self.ended < TURN_SECONDS:
            self.ended = None
        return self.ended is not None

    def put_right(self, rows, now):
        """Runs that ended with Studio start again soon; a clock set back must not hold a row for years."""
        changed = False
        for row in rows:
            started = row.get("started")
            if started is not None and row["id"] not in self.active:
                lost = {"at": started, "error": i18n.msg("schedule.interrupted")}
                if row.get("file"):
                    lost["file"] = row["file"]
                row["history"] = kept([lost, *row["history"]], KEPT_FILES if row.get("watch") else KEPT_RUNS)
                self.postpone(row, now)
                changed = True
            due = upcoming(row, now)
            # A time of day moves with the clock of the computer: after a journey it is another moment
            if row["enabled"] and due and (row["next"] > due or not row.get("minutes") and not row.get("tries")
                                           and now < row["next"] != due):
                row["next"] = due
                changed = True
        return changed

    @staticmethod
    def postpone(row, now):
        """Try again soon, a few times; then at the regular time. A run by hand leaves the regular time alone."""
        row.pop("started", None)
        hand = row.pop("by_hand", False)
        key = "hand_tries" if hand else "tries"
        tries = row.get(key, 0)
        again = tries in range(len(RETRY_SECONDS))
        due = upcoming(row, now)
        if again:
            row[key] = tries + 1
        else:
            row.pop(key, None)
            row.pop("file", None)
        if hand:
            if again:
                row["manual"] = now + RETRY_SECONDS[tries]
        elif again:
            soon = now + RETRY_SECONDS[tries]
            row["next"] = min(soon, due) if due else soon
        else:
            row["next"] = due or row["next"]
            if row.get("once"):
                row["enabled"] = False

    @staticmethod
    def due(rows, now, wait=0):
        """What runs next: first what the person started, then what waits longest, so that a slow workflow cannot
        keep the others back. `wait`: only what has waited that long already. A repeat has had its wait."""
        def ready(at, repeat):
            return at + (0 if repeat else wait) <= now
        hand = [row for row in rows if "manual" in row and ready(row["manual"], row.get("hand_tries"))]
        if hand:
            return min(hand, key=lambda row: row["manual"])
        return min((row for row in rows if row["enabled"] and ready(row["next"], row.get("tries"))
                    and (not row.get("watch") or "file" in row)),
                   key=lambda row: row["next"], default=None)

    async def arrived(self, rows, now, wanted=None, busy=False):
        """(id, name) of a new file in a watched folder. `wanted`: the person asked to look into this one now.
        `busy`: only a file that has waited long enough."""
        for row in [wanted] if wanted else rows:
            uid, watch = row["id"], row.get("watch")
            if not watch or not wanted and not (row["enabled"] and self.inbox.due(uid, now)):
                continue
            try:
                name = await asyncio.to_thread(self.inbox.look, uid, watch)
                if wanted and name is None and self.inbox.pending.get(uid):
                    await asyncio.sleep(SETTLE_SECONDS)  # is somebody still writing to it?
                    name = await asyncio.to_thread(self.inbox.look, uid, watch)
            except WissenError as exc:
                self.notes[uid] = {"at": now, "error": exc.detail}
                self.arrivals.pop(uid, None)
                continue
            self.notes.pop(uid, None)
            before = self.arrivals.pop(uid, {})
            if name is not None:
                # Several can arrive together: each has its own time, also while another one of them runs
                since = {new: before.get(new, now) for new in (name, *self.inbox.pending.get(uid, ()))}
                start = wanted or not busy or now - since[name] >= TURN_SECONDS
                if start:
                    del since[name]
                if since:
                    self.arrivals[uid] = since
                if start:
                    return uid, name
            if wanted:
                self.notes[uid] = {"at": now}
        return None

    async def tick(self):
        if not self.path.exists():
            return
        s = self.studio
        rows = self.read()
        now = time.time()
        self.inbox.keep_only({row["id"] for row in rows})
        if self.put_right(rows, now):
            self.save(rows)
        why = self.waiting()
        if why == "battery" and self.due(rows, now):
            # the last reading can be half a minute old, and somebody may just have plugged in the adapter
            await asyncio.to_thread(s.betrieb.refresh)
            rows = self.read()  # the person may have paused or removed one meanwhile
            why = self.waiting()
        busy = why == "busy"
        if why and not busy or self.active or self.owes():
            return
        row = self.due(rows, now, TURN_SECONDS if busy else 0)
        if not row or row.get("watch") and "file" not in row:
            if enterprise.managed():
                return  # no folder outside the volume, also when a restored list names one
            found = await self.arrived(rows, now, row, busy)
            uid = found[0] if found else row and row["id"]
            rows = self.read()
            row = next((r for r in rows if r["id"] == uid and (r["enabled"] or "manual" in r)), None)
            if not row:
                return
            if not found:
                row.pop("manual", None)
                self.save(rows)
                return
            row["file"] = found[1]
            self.inbox.take(*found)
        await self.run(row, rows, now, busy)

    async def run(self, row, rows, now, turn=False):
        """`turn`: Studio is busy. The run waits for what is being made now, and the queue waits for the run."""
        s = self.studio
        spec = Spec.model_validate(row)
        uid = row["id"]
        due = not spec.watch and row["enabled"] and row["next"] <= now
        # Started by hand while its regular run was due as well: one run is enough
        hand = row.pop("manual", None) is not None and not due
        result = {"at": now}
        if hand:
            row["by_hand"] = result["by_hand"] = True
        elif not spec.watch:
            if late := missed(row, now):
                result["late"] = late
            row["next"] = upcoming(row, now) or row["next"]
        if spec.watch:
            result["file"] = row["file"]
        row["started"] = now
        self.save(rows)
        run = self.active[uid] = Run(foreign=bool(spec.watch or spec.knowledge))
        retry = False
        try:
            text = spec.text
            if spec.watch:
                text, result["file_cut"] = await self.inbox.text(row["watch"], row["file"])
            if spec.knowledge:
                text, result["sources"] = with_passages(text, await s.wissen.search(text[:1000], folder=spec.folders))
            text = await self.steps(spec, text, run, result, turn)
            if text is None:
                return
            result["text"] = text[:KEPT_CHARS]
            result["shortened"] = len(text) > KEPT_CHARS
            if spec.save and text.strip() and not run.stopped:
                await self.keep(spec, text, result)
        except CutOff as exc:
            result["text"] = exc.text[:KEPT_CHARS]
            result["truncated"] = True
        except HTTPException as exc:
            result["error"] = str(exc.detail)[:500]
            # Studio was busy or short of memory: nothing is wrong with the workflow
            retry = exc.status_code in (429, 503)
        except (WissenError, DocumentError) as exc:
            result["error"] = str(exc.detail)[:500]
            retry = exc.status == 503
        except Exception:
            log.exception("Scheduled workflow failed")
            result["error"] = i18n.msg("schedule.failed")
        finally:
            self.active.pop(uid, None)
        for_update = self.read()
        for item in for_update:
            if item["id"] == uid and (item["enabled"] or hand) and not run.stopped:
                item["history"] = kept([result, *item["history"]], KEPT_FILES if spec.watch else KEPT_RUNS)
                if retry:
                    self.postpone(item, time.time())
                else:
                    for key in ("started", "by_hand", "file", "hand_tries" if hand else "tries"):
                        item.pop(key, None)
                    if not hand and not spec.watch:
                        item["next"] = upcoming(row, time.time()) or item["next"]
                        item["enabled"] = not spec.once
                self.save(for_update)
                # No text of the result: the system keeps its notifications and may show them on the locked screen
                s.bus.publish("schedule", {"id": uid, "name": spec.name, "at": now, "notify": spec.notify and not retry,
                                           "ok": not ("error" in result or "truncated" in result)})

    async def steps(self, spec, text, run, result, turn):
        """The answer after all steps. None: the run was stopped."""
        infer, bench = partial(complete, self.infer), self.studio.workbench
        bench.turn = turn
        try:
            if spec.graph:
                return await execute_graph(spec, text, infer, run, result)
            for instruction in spec.steps:
                if run.stopped:
                    return None
                response = await infer(instruction, text, spec.profile, run)
                if response is None:
                    return None
                text = response["text"]
                if not response.get("skipped") or "model" not in result:
                    result["model"] = response["model"]
            return text
        finally:
            self.ended = time.time()
            if turn:
                bench.turn = False
                self.studio.jobs.wake()

    async def keep(self, spec, text, result):
        """Save the whole result as a new file. If that fails, the result is still in the list."""
        folders = self.studio.wissen.folders
        name = f"{spec.name} {Path(result['file']).stem}" if spec.watch else spec.name
        try:
            if enterprise.managed():
                raise WissenError(403, i18n.msg("schedule.no_files"))
            path = await asyncio.to_thread(save_file, folders, spec.save.model_dump(), name, text)
            result["saved"] = folders.display(path)
            await asyncio.to_thread(self.inbox.wrote, path)
        except WissenError as exc:
            result["save_error"] = exc.detail

    async def serve(self):
        while True:
            try:
                await asyncio.wait_for(self.wake.wait(), 15)
            except TimeoutError:
                pass
            self.wake.clear()
            try:
                await self.tick()
            except Exception:
                log.exception("Scheduled workflow unavailable")


def register(app, studio, infer):
    schedules = Schedules(studio, infer)
    path = "/api/workspace/schedules"

    @app.get(path)
    async def listing():
        return schedules.view()

    @app.post(path)
    async def add(body: Spec):
        await schedules.add(body)
        return schedules.view()

    @app.post(path + "/{uid}/{action}")
    async def change(uid: str, action: Literal["pause", "resume", "remove", "run", "stop"]):
        schedules.update(uid, action)
        return schedules.view()

    return schedules
