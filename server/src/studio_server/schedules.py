"""Persisted, explicitly approved text workflows. No commands or external actions."""
import asyncio
import hashlib
import json
import logging
import re
import time
import unicodedata
from functools import partial
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from . import enterprise, i18n
from .documents import DocumentError
from .folder_drives import is_note
from .knowledge import WissenError
from .models import ModelError
from .schedule_files import (
    SETTLE_SECONDS,
    Inbox,
    Read,
    SaveTo,
    Watch,
    changed,
    file_text,
    folder_of,
    newest,
    no_folder,
    read_anew,
)
from .schedule_files import save as save_file
from .schedule_times import missed, moment, upcoming
from .storage import PART_DEPTH, fitting, load_or_set_aside, too_deep, write_json
from .videos import WORKING

log = logging.getLogger(__name__)

i18n.register({
    "schedule.limit": {"de": "Maximal 20 geplante Abläufe.", "en": "Up to 20 scheduled workflows."},
    "schedule.missing": {"de": "Ablauf nicht gefunden.", "en": "Workflow not found."},
    "schedule.failed": {
        "en": "This run did not work. Check the model and what goes into the workflow.",
        "de": "Dieser Lauf hat nicht geklappt. Prüf das Modell und das, was in den Ablauf hineingeht.",
    },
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
    "schedule.reads": {"de": "Dieser Ablauf liest bei jedem Lauf neu, was im Ordner {folder} liegt. Das kann erst ein neueres Studio.",
                       "en": "This workflow reads what is in the folder {folder} anew at every run. Only a newer Studio can do that."},
    "schedule.no_model": {"de": "Das Modell für diesen Ablauf ist nicht mehr installiert. Wähl mit „Ändern“ ein anderes.",
                          "en": "The model for this workflow is no longer installed. Choose another one with “Change”."},
    "schedule.no_step": {"de": "Die Vorlage in Schritt {n} nennt Schritt {step}, aber davor gibt es keinen solchen Schritt.",
                         "en": "The template in step {n} names step {step}, but no such step comes before it."},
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
LISTED_FILES = 300  # of a folder, to choose one
IDLE_SECONDS = 15  # between two looks at what is due
# What a row holds only while it runs, is due by hand or will be tried again
RUN_KEYS = ("manual", "by_hand", "started", "file", "tries", "hand_tries")
FOLDERS = ("watch", "read", "save")
# What starts a run or brings one back. For Studio 4.0.1, which knows no `read`, it stands aside in the file (`to_disk`)
STARTS = ("enabled", *RUN_KEYS)
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_LAST_MOMENT = 253_402_300_799  # the year 9999: no clock and no page knows a later one
_RUN = {**dict.fromkeys(("text", "form", "model", "error", "file", "saved", "save_error"), str),
        **dict.fromkeys(("sources", "read", "unread"), [str])}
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
    # Instead of `text`: files that every run reads anew
    read: Read | None = None
    save: SaveTo | None = None
    notify: bool = False
    profile: Literal["normal", "praezise", "kreativ"] = "normal"
    model: str | None = Field(default=None, min_length=1, max_length=200)  # without one, the chosen chat model
    knowledge: bool = False
    folders: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(default=None, min_length=1, max_length=20)
    approved: Literal[True]
    # Folders the person chose anew in a schedule that is there already. The path alone does not tell: on another drive
    # with the same letter it is the same one
    picked: list[Literal["watch", "read", "save"]] = Field(default_factory=list, max_length=3, exclude=True)

    @model_validator(mode="after")
    def check_steps(self):
        if bool(self.graph) == bool(self.steps):
            raise ValueError("Choose one workflow")
        if sum(map(bool, (self.minutes, self.at, self.once, self.watch))) != 1 or self.days and not self.at:
            raise ValueError("Choose one time")
        if self.once:
            moment(self.once)
        if self.read and (self.text or self.watch) or not (self.text or self.watch or self.read):
            raise ValueError("Choose one text")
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


def named(node):
    """The steps a template names: {{1}}."""
    return {int(step) for step in re.findall(r"\{\{([0-9]+)\}\}", node.instruction)} if node.kind == "substitute" else set()


def together(forms):
    """How a text is written that is made of these. None: an answer of the model (Markdown). "lines": the person's own lines,
    every sign in them means itself. "mixed": both, for example a template around an answer (web: lib/flow.ts formsOf)."""
    found = set(forms)
    return found.pop() if len(found) == 1 else "mixed" if found else "lines"


_CODE = re.compile(r"(^[ \t]*```.*?(?:^[ \t]*```|\Z)|`[^`\n]+`)", re.MULTILINE | re.DOTALL)


def line_by_line(text):
    """Markdown that keeps every line and what is in it: "14. Mai" below "3. Mai" would become the 4th, and "5*3*2" 532
    (web: lib/results.ts)."""
    parts = _CODE.split(text)
    for i in range(0, len(parts), 2):
        part = re.sub(r"^([ \t]*[0-9]+)([.)])(?=[ \t])", r"\1\\\2", parts[i], flags=re.MULTILINE)
        parts[i] = re.sub(r"(?<=[^\W_])\*(?=[^\W_])", r"\\*", part).replace("\n", "  \n")
    return "".join(parts)


def substitute(template, variables):
    remaining = 100000

    def replace(match):
        nonlocal remaining
        value = variables[int(match[1]) if match[1].isdigit() else match[1]]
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


def alphabetical(line):
    """As in a phone book: "Äpfel" beside "Apfel", small letters among the big ones, 9 before 10 (web: lib/flow.ts)."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", line) if not unicodedata.category(c).startswith("M"))
    plain = re.sub("[0-9]+", lambda number: number[0].rjust(20, "0"), plain.lower().replace("ß", "ss"))
    return plain.encode("utf-16-be", "surrogatepass"), line.encode("utf-16-be", "surrogatepass")


async def execute_graph(spec, source, infer, run, result):
    """Run approved text-only nodes in topological order, with a single local inference slot."""
    values, forms = {}, {}
    consumed = set()
    # here and not in Spec, or an entry from an older Studio would count as damaged
    for i, node in enumerate(spec.graph):
        if lost := named(node) - {before.id for before in spec.graph[:i]}:
            raise HTTPException(422, i18n.msg("schedule.no_step", n=node.id, step=min(lost)))
    for node in spec.graph:
        if run.stopped:
            return ""
        used = {*node.parents, *named(node)}
        consumed |= used
        inputs = [values[key] for key in node.parents if values[key] is not None]
        text = bounded(("\n\n" if node.kind == "mergeText" else "\n").join(inputs) if node.parents else source)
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
                    **{key: values[key] or "" for key in named(node)},
                })
            elif node.kind in ("unique", "sortLines"):
                lines = text.replace("\r\n", "\n").split("\n")
                text = "\n".join(dict.fromkeys(lines) if node.kind == "unique" else
                                 sorted(lines, key=alphabetical))
            bounded(text)
        values[node.id] = text
        form = together(forms[key] for key in used if values[key] is not None)
        forms[node.id] = None if node.kind == "infer" else form if node.kind == "mergeText" else form or "mixed"
    ends = [node for node in spec.graph if node.id not in consumed and values[node.id] is not None]
    result["empty"] = not ends
    if ends and (form := together(forms[node.id] for node in ends)):
        result["form"] = form
    return "\n\n".join(values[node.id] for node in ends)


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
                    and isinstance(row.get("disks", {}), dict) and all(map(is_note, row.get("disks", {}).values()))
                    and all(fitting(run, _RUN) == run and is_moment(run["at"]) and is_moment(run.get("late", 0))
                            and type(run.get("left", 0)) is int for run in row["history"]))
    except (ValueError, TypeError, KeyError):
        return False


def shown(row):
    """A checked row for the page, only with the fields that `sound` looked at."""
    known = {key: row[key] for key in (*Spec.model_fields, "id", "enabled", "next", "manual", "file", "tries", "damaged") if key in row}
    runs = [{**{key: run[key] for key in ("at", "late", "left", *_RUN) if key in run}, **{key: bool(run[key]) for key in _RUN_FLAGS if key in run}}
            for run in row["history"]]
    return {**known, "history": runs}


def at_rest(row):
    """Off, and nothing left of a run: this row starts only after the person switched it on."""
    return {**{key: value for key, value in row.items() if key not in (*RUN_KEYS, "held")}, "enabled": False}


def to_disk(row, folder):
    """Studio 4.0.1 would call a row without a text damaged and advise to remove it. Instead it finds one that is paused, with
    a text that says what the schedule does."""
    return {**{key: value for key, value in row.items() if key not in STARTS}, "enabled": False,
            "text": i18n.msg("schedule.reads", folder=folder), "held": {key: row[key] for key in STARTS if key in row}}


def from_disk(row):
    if not isinstance(row, dict) or not row.get("read"):
        return row
    held = row.get("held")
    return {**{key: value for key, value in row.items() if key != "held"}, "text": "",
            **{key: held[key] for key in STARTS if isinstance(held, dict) and key in held}}


def checked(row):
    """The row as it is, or a switched-off stand-in that keeps the damaged entry for the person."""
    row = from_disk(row)
    if sound(row):
        return row
    kept, uid = row, None
    name = row.get("name") if isinstance(row, dict) else None
    if isinstance(row, dict) and "damaged" in row and row.get("enabled") is False:
        # Already a stand-in. An older Studio makes one of an entry it does not know (a time of day, a folder)
        kept = from_disk(row["damaged"])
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
    def __init__(self, foreign=False, model=None):
        self.stopped = False
        self.foreign = foreign  # text of files goes along: from a folder or from the knowledge
        self.model = model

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
        write_json(self.path, [to_disk(row, self.rules(row, "read").display(Path(row["read"]["folder"]))) if row.get("read") else row
                               for row in data], mode=0o600)

    def view(self):
        now = time.time()
        why = self.waiting()
        rows = []
        for row in self.read():
            uid, watch = row["id"], row.get("watch")
            runs = uid in self.active
            due = "manual" in row or row["enabled"] and (row["next"] <= now and (not watch or "file" in row)
                                                         or watch and (uid in self.arrivals or why not in (None, "busy")))
            rows.append(dict(
                shown(row), running=runs, waiting=("next" if self.behind() else None) if runs else why if due else None,
                shown={key: self.rules(row, key).display(Path(row[key]["folder"])) for key in FOLDERS if row.get(key)},
                **{"looked": self.inbox.looked.get(uid), "note": self.notes.get(uid),
                   "files_waiting": len(self.inbox.pending.get(uid, ())) if row["enabled"] else 0} if watch else {}))
        return rows

    def rules(self, row, key):
        """What `folders` says about the folder of a schedule. Each one goes with the drive it was chosen on."""
        return self.studio.wissen.folders.own(row[key]["folder"], row.get("disks", {}).get(key))

    def check_folders(self, uid, spec, before=None):
        """May this schedule use its folders? Returns their drives. What is in a watched one now is not new. `before`: the
        entry as it was. A folder that stays needs its own drive: another one in its place was not chosen."""
        disks = {}
        try:
            for key in FOLDERS:
                target = getattr(spec, key)
                if not target:
                    continue
                if enterprise.managed():
                    raise WissenError(403, i18n.msg("schedule.no_files"))
                folders, disk = self.studio.wissen.folders, None
                if before and (before.get(key) or {}).get("folder") == target.folder and key not in spec.picked:
                    own = self.rules(before, key)
                    if folder_of(own, target.folder):
                        disk = before.get("disks", {}).get(key)
                    elif own.unplugged(target.folder) is not None:
                        raise no_folder(own, target.folder, "save" if key == "save" else "watch")
                if disk := disk or folders.disk(folders.check(target.folder)):
                    disks[key] = disk
            if spec.watch:
                self.inbox.look(uid, spec.watch.model_dump(), disks.get("watch"))
        except WissenError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        return disks

    def files(self, raw, uid=None):
        """The files a run could read in this folder, the newest first. `uid`: the schedule that reads it already."""
        folders = self.studio.wissen.folders
        try:
            if enterprise.managed():
                raise WissenError(403, i18n.msg("schedule.no_files"))
            row = next((row for row in self.read() if row["id"] == uid and (row.get("read") or {}).get("folder") == raw), None)
            if row:  # its drive can have another letter now, or not be connected
                folders = self.rules(row, "read")
                folder = folder_of(folders, raw)
                if folder is None:
                    raise no_folder(folders, raw)
            else:
                folder = folders.check(raw)
                folders = folders.own(raw, folders.disk(folder))
            present = self.inbox.material(folders, raw, folder)
        except WissenError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        names = newest(present)
        return {"files": [{"name": name, "at": changed(present[name]) / 1e9} for name in names[:LISTED_FILES]], "count": len(names)}

    async def add(self, spec):
        uid = uuid4().hex
        disks = await asyncio.to_thread(self.check_folders, uid, spec)
        rows = self.read()
        if len(rows) >= 20:
            raise HTTPException(409, i18n.msg("schedule.limit"))
        due = upcoming(spec.model_dump(), time.time())
        if spec.once and due is None:
            raise HTTPException(422, i18n.msg("schedule.past"))
        rows.append(dict(spec.model_dump(), id=uid, history=[], enabled=True, next=due or 0, **({"disks": disks} if disks else {})))
        self.save(rows)

    def find(self, uid, damaged=False):
        rows = self.read()
        row = next((r for r in rows if r["id"] == uid), None)
        if row is None:
            raise HTTPException(404, i18n.msg("schedule.missing"))
        if "damaged" in row and not damaged:
            raise HTTPException(409, i18n.msg("schedule.damaged"))
        return rows, row

    async def edit(self, uid, spec):
        """Other details for the same entry: its results stay, a run with the old ones ends."""
        _, before = self.find(uid)
        disks = await asyncio.to_thread(self.check_folders, uid, spec, before)
        rows, row = self.find(uid)
        now, new = time.time(), spec.model_dump()
        due = upcoming(new, now)
        over = bool(row.get("once")) and upcoming(row, now) is None
        timing = ("minutes", "at", "days", "once", "watch")
        same = all(row.get(key) == new[key] for key in timing)
        if spec.once and due is None and not same:
            raise HTTPException(422, i18n.msg("schedule.past"))
        if same and due and "tries" not in row and row["next"] > now:
            due = row["next"]  # "every hour" does not begin again because of a word
        if uid in self.active:
            self.active[uid].stopped = True
        self.arrivals.pop(uid, None)
        self.notes.pop(uid, None)
        for key in (*RUN_KEYS, "disks"):
            row.pop(key, None)
        if disks:
            row["disks"] = disks
        # The time of a single run was over, now it has another one: it is on again. A paused entry stays paused
        row.update(new, next=due or 0, enabled=(row["enabled"] or over) and (due is not None or bool(spec.watch)))
        self.save(rows)
        if not spec.watch:  # if it watches a folder again some day, what is in it then is not new
            await asyncio.to_thread(self.inbox.keep_only, {other["id"] for other in rows} - {uid})

    def update(self, uid, action):
        rows, row = self.find(uid, damaged=action == "remove")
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
                look = partial(self.inbox.look, uid, watch, row.get("disks", {}).get("watch"), **{"quiet": 0} if wanted else {})
                name = await asyncio.to_thread(look)
                if wanted and name is None and self.inbox.pending.get(uid):
                    await asyncio.sleep(SETTLE_SECONDS)  # is somebody still writing to it?
                    name = await asyncio.to_thread(look)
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
        """Runs what is due next. Did something run?"""
        if not self.path.exists():
            return False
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
            return False
        row = self.due(rows, now, TURN_SECONDS if busy else 0)
        if not row or row.get("watch") and "file" not in row:
            if enterprise.managed():
                return False  # no folder outside the volume, also when a restored list names one
            found = await self.arrived(rows, now, row, busy)
            uid = found[0] if found else row and row["id"]
            rows = self.read()
            row = next((r for r in rows if r["id"] == uid and (r["enabled"] or "manual" in r)), None)
            if not row:
                return False
            if not found:
                row.pop("manual", None)
                self.save(rows)
                return False
            row["file"] = found[1]
            self.inbox.take(*found)
        await self.run(row, rows, now, busy)
        return True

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
        run = self.active[uid] = Run(foreign=bool(spec.watch or spec.read or spec.knowledge), model=spec.model)
        retry = False
        try:
            text = spec.text
            if spec.watch:
                text, result["file_cut"] = await file_text(self.rules(row, "watch"), row["watch"]["folder"], row["file"])
            elif spec.read:
                if enterprise.managed():
                    raise WissenError(403, i18n.msg("schedule.no_files"))
                text, about = await read_anew(self.inbox, self.rules(row, "read"), row["read"], lambda: run.stopped)
                result.update(about)
            if spec.knowledge:
                text, result["sources"] = with_passages(text, await s.wissen.search(text[:1000], folder=spec.folders))
            text = await self.steps(spec, text, run, result, turn)
            if text is None:
                return
            result["text"] = text[:KEPT_CHARS]
            result["shortened"] = len(text) > KEPT_CHARS
            if spec.save and text.strip() and not run.stopped:
                await self.keep(row, spec, text, result)
        except CutOff as exc:
            result["text"] = exc.text[:KEPT_CHARS]
            result["truncated"] = True
        except HTTPException as exc:
            result["error"] = str(exc.detail)[:500]
            # Studio was busy or short of memory: nothing is wrong with the workflow
            retry = exc.status_code in (429, 503)
        except (WissenError, DocumentError, ModelError) as exc:
            missing = isinstance(exc, ModelError) and exc.code in ("not_found", "not_installed")
            result["error"] = i18n.msg("schedule.no_model") if missing else str(exc.detail)[:500]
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

    async def keep(self, row, spec, text, result):
        """Save the whole result as a new file. If that fails, the result is still in the list."""
        name = f"{spec.name} {Path(result['file']).stem}" if spec.watch else spec.name
        try:
            if enterprise.managed():
                raise WissenError(403, i18n.msg("schedule.no_files"))
            form = result.get("form")
            if form == "mixed" or form and spec.save.format == "md":
                text = line_by_line(text)
            folders = self.rules(row, "save")
            path = await asyncio.to_thread(save_file, folders, spec.save.model_dump(), name, text, lines=form == "lines")
            result["saved"] = folders.display(path)
            source = "read" if spec.read else "watch" if spec.watch else None
            await asyncio.to_thread(self.inbox.wrote, path, source and folder_of(self.rules(row, source), row[source]["folder"]))
        except WissenError as exc:
            result["save_error"] = exc.detail

    async def serve(self):
        ran = False
        while True:
            try:
                # Files that came together run one after the other; `arrivals` is what waits for its turn
                await asyncio.wait_for(self.wake.wait(), 0.1 if ran and self.arrivals else IDLE_SECONDS)
            except TimeoutError:
                pass
            self.wake.clear()
            ran = False
            try:
                ran = await self.tick()
            except Exception:
                log.exception("Scheduled workflow unavailable")


def register(app, studio, infer):
    schedules = Schedules(studio, infer)
    path = "/api/workspace/schedules"

    @app.get(path)
    async def listing():
        return schedules.view()

    @app.get(path + "/files")
    async def files(folder: str = Query(min_length=1, max_length=2000), schedule: str | None = Query(default=None, max_length=64)):
        return await asyncio.to_thread(schedules.files, folder, schedule)

    @app.post(path)
    async def add(body: Spec):
        await schedules.add(body)
        return schedules.view()

    @app.put(path + "/{uid}")
    async def edit(uid: str, body: Spec):
        await schedules.edit(uid, body)
        return schedules.view()

    @app.post(path + "/{uid}/{action}")
    async def change(uid: str, action: Literal["pause", "resume", "remove", "run", "stop"]):
        schedules.update(uid, action)
        return schedules.view()

    return schedules
