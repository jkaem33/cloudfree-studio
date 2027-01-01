"""An agent that works in one folder: it looks around, writes a plan, and proposes changes to text files.
Word, Excel, PowerPoint and PDF files it only reads (`Reader`).

The person chooses the folder, the goal and the rights of each run:

- "read": only list, search and read. The result is a report.
- "ask" (default): every change waits as a proposal until the person accepts it.
- "allow": changes are written at once, still with a restore point.

The rights are checked here for every action (`_do`), not only written in the prompt. Whatever a file or the model
says, there is nothing an action could start: no command, no program, no network, nothing outside the folder
(agent_files.py). Every write keeps a copy first, removing means the Trash (agent_states.py).

One answer of the chat model is one action (agent_protocol.py), asked for with `Assistant.start_api` like a workflow
step: it waits for its turn, and there is never a second large model in memory. A run goes: plan (only looking), the
person agrees, work, then a check in a fresh context whether the goal is reached. If not, it goes on, up to the
number of rounds the person chose and `STEPS_MAX` steps.

    data/agent/runs/<id>/run.json        what the page shows: goal, plan, tasks, steps, changes
                        /history.json    the conversation with the model, to go on later
                        /change-<n>.json the texts of a proposal

The page reads a run once and then follows numbered events (`assistant.Run`), also after a reload.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import secrets
import shutil
import textwrap
import time
from pathlib import Path
from typing import Any, Collection, Iterable, Literal

from fastapi import FastAPI, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sse_starlette import EventSourceResponse

from . import i18n, local_api
from .agent_files import NEW_FILE, READ_LINE_MAX, Folder, Refused, digest, is_document, secret_name, secret_text, writable
from .agent_protocol import (
    CHANGE,
    CHECK_PROMPT,
    CHECK_TASKS,
    LOOK,
    Action,
    NotNow,
    Watch,
    open_tasks,
    parse,
    parse_verdict,
    plan_text,
    system_prompt,
    tasks_in,
    tasks_of,
)
from .agent_states import States, Write
from .assistant import Run
from .documents import MAX_UPLOAD_BYTES, PAGED, DocumentError, estimate_tokens, extract_isolated, text_tokens
from .folder_drives import is_note
from .i18n import msg
from .knowledge import Folders, WissenError, _fold
from .llm import CacheUse
from .prefix_cache import MIN_TOKENS as CACHE_FROM
from .storage import now_iso, read_json, write_json
from .text_edits import EditError, LineDiff, apply_blocks, leave_out, lines_of, newlines
from .text_encoding import GUESSED

log = logging.getLogger("studio.agent")

RUNS_KEPT = 20
STEPS_MAX = 60  # each time the person starts the agent or lets it go on
PLAN_STEPS_MAX = 15
ROUNDS_MAX = 6
TRIES = 3  # answers in a row that are no action
NOT_NOW_MAX = 6  # answers in a row with a proper action that is not possible now; also the same look again before a plan
SAME_MAX = 3  # the same action in a row
ANSWER_TOKENS = 4096
CONTINUES = 3  # a long new file goes on this often after the length limit
CONTEXT_TOKENS = 20_000  # more makes every step slow, and small models lose the thread
READ_LINES = 300
READ_CHARS = 12_000
OVERVIEW = 120
RESULT_KEPT = 6000
CHECK_CHARS = 16_000
WHOLE_CHARS = 30_000  # up to here a file may also come back as a whole
SKIPPED_MAX = 300
OPENED_MAX = 1000
DOCUMENT_CHARS = 1_000_000  # of one Word, Excel, PowerPoint or PDF file
DOCUMENT_LINE = 1000  # a paragraph is one line in there
DOCUMENTS_KEPT = 30_000_000  # characters of all of them together
SEARCH_DOCUMENTS_SECONDS = 120.0  # for the ones no step has read before
LIVE_SECONDS = 1.0
RUNNING = ("planning", "working", "checking")
# What only shows when a file is opened; before, its name and size counted it among those the agent can read
_NOT_READABLE = tuple(f"agent.file.{why}" for why in ("scan", "locked", "no_words", "broken", "binary", "secret", "denied"))
_ID = re.compile(r"[0-9a-f]{12}")

i18n.register({
    # A note is kept with its numbers (`_step`), and the words for them are chosen when it is shown (`_localized`)
    "agent.step.list": {"en": "{n} entries", "de": "{n} Einträge"},
    "agent.step.list.one": {"en": "1 entry", "de": "1 Eintrag"},
    "agent.found.one": {"en": "1 place in 1 file", "de": "1 Stelle in 1 Datei"},
    "agent.found.one_file": {"en": "{n} places in 1 file", "de": "{n} Stellen in 1 Datei"},
    "agent.found.other": {"en": "{n} places in {files} files", "de": "{n} Stellen in {files} Dateien"},
    "agent.step.search": {"en": "{found}", "de": "{found}"},
    "agent.step.search_early": {"en": "{found}; there may be more", "de": "{found}; es kann noch mehr geben"},
    "agent.step.search_left": {
        "en": "{found}; {left} files could not be searched", "de": "{found}; {left} Dateien ließen sich nicht durchsuchen"},
    "agent.step.search_left.one": {"en": "{found}; 1 file could not be searched", "de": "{found}; 1 Datei ließ sich nicht durchsuchen"},
    "agent.step.search_rest": {"en": "{found}; {left} files are still to be read", "de": "{found}; {left} Dateien sind noch nicht gelesen"},
    "agent.step.search_rest.one": {"en": "{found}; 1 file is still to be read", "de": "{found}; 1 Datei ist noch nicht gelesen"},
    "agent.step.read": {"en": "Lines {a} to {b} of {n}", "de": "Zeilen {a} bis {b} von {n}"},
    "agent.step.read_guessed": {
        "en": "Lines {a} to {b} of {n}, read as an older Windows text file",
        "de": "Zeilen {a} bis {b} von {n}, gelesen als ältere Windows-Textdatei"},
    "agent.step.empty": {"en": "The file is empty", "de": "Die Datei ist leer"},
    "agent.step.proposed": {"en": "Proposed", "de": "Vorgeschlagen"},
    "agent.step.written": {"en": "Written", "de": "Geschrieben"},
    "agent.step.same": {"en": "Nothing to change", "de": "Nichts zu ändern"},
    "agent.step.tasks": {"en": "{n} tasks", "de": "{n} Aufgaben"},
    "agent.step.tasks.one": {"en": "1 task", "de": "1 Aufgabe"},
    "agent.step.plan": {"en": "Plan with {n} tasks", "de": "Plan mit {n} Aufgaben"},
    "agent.step.plan.one": {"en": "Plan with 1 task", "de": "Plan mit 1 Aufgabe"},
    "agent.step.finish": {"en": "The agent is done", "de": "Der Agent ist fertig"},
    "agent.step.unclear": {
        "en": "The answer was not usable, the agent asks again", "de": "Die Antwort war nicht brauchbar, der Agent fragt noch einmal"},
    "agent.step.not_now": {
        "en": "That is not possible now, the agent asks again", "de": "Das geht jetzt nicht, der Agent fragt noch einmal"},
    "agent.step.no_fit": {
        "en": "The change did not fit the file, the agent tries again",
        "de": "Die Änderung passte nicht zur Datei, der Agent versucht es noch einmal"},
    "agent.step.repeated": {"en": "The same step again, left out", "de": "Noch einmal derselbe Schritt, ausgelassen"},
    "agent.step.reached": {"en": "Goal reached", "de": "Ziel erreicht"},
    "agent.step.not_reached": {"en": "Goal not reached yet", "de": "Ziel noch nicht erreicht"},
    "agent.step.check_unclear": {"en": "The check gave no clear answer", "de": "Die Prüfung gab keine klare Antwort"},
    "agent.file.exists_now": {
        "en": "{path} already exists. Read it, then use \"edit\".", "de": "{path} gibt es schon. Der Agent muss sie erst lesen."},
    "agent.file.on_the_way": {
        "en": "You already proposed to delete or move {path}.", "de": "Für {path} ist schon Löschen oder Verschieben vorgeschlagen."},
    "agent.file.no_text": {"en": "{path} is not a text file.", "de": "{path} ist keine Textdatei."},
    "agent.run.rounds": {
        "en": "The agent used all {n} rounds. You can let it go on.", "de": "Der Agent hat alle {n} Durchgänge gebraucht. Du kannst ihn weiterarbeiten lassen."},
    "agent.run.limit": {
        "en": "The agent stopped after {n} steps. You can let it go on.",
        "de": "Der Agent hat nach {n} Schritten aufgehört. Du kannst ihn weiterarbeiten lassen."},
    "agent.run.stuck": {
        "en": "The agent repeated the same step again and again.", "de": "Der Agent hat immer wieder denselben Schritt gemacht."},
    "agent.run.unclear": {
        "en": "The model did not answer in the form the agent needs. A larger chat model manages this better.",
        "de": "Das Modell hat nicht in der Form geantwortet, die der Agent braucht. Ein größeres Chatmodell kann das besser."},
    "agent.run.no_plan": {
        "en": "The model wrote no plan. Try again, or start without a plan.",
        "de": "Das Modell hat keinen Plan geschrieben. Versuch es noch einmal oder starte ohne Plan."},
    "agent.run.not_checked": {
        "en": "Whether the goal is reached could not be checked. Look at the result yourself.",
        "de": "Ob das Ziel erreicht ist, ließ sich nicht prüfen. Sieh dir das Ergebnis selbst an."},
    "agent.run.interrupted": {"en": "Studio was closed during this run.", "de": "Studio wurde während dieses Laufs beendet."},
    "agent.run.failed": {"en": "Something went wrong: {reason}", "de": "Etwas ist schiefgegangen: {reason}"},
    "agent.run.one": {
        "en": "The agent is already working. Wait until it is done, or stop it.",
        "de": "Der Agent arbeitet schon. Warte, bis er fertig ist, oder stopp ihn."},
    "agent.run.pick_again": {
        "en": "The run with this folder was deleted, so Studio does not know which drive the folder was on. Choose it again.",
        "de": "Der Lauf mit diesem Ordner ist gelöscht. Deshalb weiß Studio nicht, auf welcher Platte der Ordner lag. Wähl ihn noch einmal aus."},
    "agent.run.gone": {"en": "This run is not there any more.", "de": "Diesen Lauf gibt es nicht mehr."},
    "agent.run.changed": {
        "en": "This proposal changed in the meantime. Look at it again.",
        "de": "Dieser Vorschlag hat sich inzwischen geändert. Sieh ihn dir noch einmal an."},
    "agent.run.no_plan_now": {"en": "There is no plan to decide about.", "de": "Es gibt gerade keinen Plan zu entscheiden."},
    "agent.run.say_what": {"en": "Write what the agent should do.", "de": "Schreib, was der Agent tun soll."},
    "agent.run.plan_open": {"en": "Decide about the plan first.", "de": "Entscheide zuerst über den Plan."},
    "agent.run.waiting": {"en": "Waiting for another answer", "de": "Wartet auf eine andere Antwort"},
    "agent.run.while_working": {
        "en": "Wait until the agent is done, or stop it.", "de": "Warte, bis der Agent fertig ist, oder stopp ihn."},
})

Rights = Literal["read", "ask", "allow"]


class Stopped(Exception):
    """The person stopped the run."""


class Broken(Exception):
    """The run cannot go on. `args`: key and values of the reason."""


_UNREAD = {"docs.password": "agent.file.locked", "docs.office_locked": "agent.file.locked", "docs.no_text": "agent.file.no_words"}
_WHY = {"agent.file.scan": "a scan without text", "agent.file.locked": "locked with a password", "agent.file.no_words": "no text in it",
        "agent.file.broken": "damaged", "agent.file.too_big": "too large", "agent.file.cloud": "only in the cloud",
        "agent.file.binary": "not a text"}
# reasons to name a file among those that were not read; the first one is no gap in a search
_CLOSED = ("agent.file.secret", "agent.file.binary", "agent.file.too_big", "agent.file.cloud", *_UNREAD.values(), "agent.file.scan",
           "agent.file.broken")


_COUNTED = tuple(f"agent.step.{what}" for what in ("list", "tasks", "plan", "search_left", "search_rest"))


def _localized(note: Any) -> str | None:
    """A stored [key, values] in the language of now."""
    if not note:
        return None
    if isinstance(note, str):
        return note
    key, values = note
    if "files" in values:
        found = "one" if values["n"] == 1 else "one_file" if values["files"] == 1 else "other"
        values = {**values, "found": msg(f"agent.found.{found}", **values)}
    if key in _COUNTED and values.get("left", values.get("n")) == 1:
        key += ".one"
    return msg(key, **values)


def _refused(exc: Refused) -> list[Any]:
    return [exc.key, exc.values]


def counts(before: str, after: str) -> tuple[int, int]:
    """Lines added and removed."""
    diff = LineDiff(lines_of(before.removesuffix("\n")), lines_of(after.removesuffix("\n")))
    same = sum(block.size for block in diff.get_matching_blocks())
    return len(diff.b) - same, len(diff.a) - same


def difference(before: str, after: str) -> str:
    """The changed places for the model, with some lines around each."""
    diff = LineDiff(lines_of(before), lines_of(after))
    if diff.rough:
        added, removed = counts(before, after)
        return f"({added} lines new, {removed} lines gone)"
    rows = []
    for group in diff.get_grouped_opcodes():
        (_, a, _, b, _), (_, _, a2, _, b2) = group[0], group[-1]
        rows.append(f"@@ -{a + 1},{a2 - a} +{b + 1},{b2 - b} @@")
        for kind, a, a2, b, b2 in group:
            if kind == "equal":
                rows += [" " + line for line in diff.a[a:a2]]
            else:
                rows += ["-" + line for line in diff.a[a:a2]] + ["+" + line for line in diff.b[b:b2]]
    return "\n".join(rows)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + "\n…"


def _size(n: int) -> str:
    return f"{n} B" if n < 1000 else f"{n / 1000:.0f} KB" if n < 1_000_000 else f"{n / 1_000_000:.1f} MB"


class Reader:
    """The texts of the Word, Excel, PowerPoint and PDF files of a run. Each file is read once, in a process of its own
    (documents.py), and kept until the run rests."""

    def __init__(self, job: "Job") -> None:
        self.job = job
        self.loop = asyncio.get_running_loop()
        self.kept: dict[str, tuple[tuple[int, int], str | Refused]] = {}

    def __call__(self, folder: Folder, rel: str, until: float | None = None) -> str:
        """In a worker thread. After `until` only what is here already."""
        try:
            stat = (folder.root / rel).lstat()
        except OSError as exc:
            raise Refused("agent.file.denied", path=rel, reason=exc.strerror or type(exc).__name__) from None
        version = stat.st_size, stat.st_mtime_ns
        known = self.kept.get(rel)
        if known is None or known[0] != version:
            if until is not None and time.monotonic() > until:
                raise Refused("agent.file.not_yet", path=rel)
            data = folder.contents(rel, MAX_UPLOAD_BYTES)
            try:
                doc = self._pages(rel, data)
                # before the lines are broken: that could split the mark of a key
                found: str | Refused = Refused("agent.file.secret", path=rel) if any(secret_text(page["text"]) for page in doc["pages"]) else self._text(doc)
            except DocumentError as exc:
                found = Refused(_UNREAD.get(exc.key or "", "agent.file.scan" if exc.scan or (exc.key or "").startswith("docs.scan")
                                            else "agent.file.broken"), path=rel)
            known = self.kept[rel] = version, found
            while len(self.kept) > 1 and sum(len(text) for _, text in self.kept.values() if isinstance(text, str)) > DOCUMENTS_KEPT:
                del self.kept[next(iter(self.kept))]
        if isinstance(known[1], Refused):
            raise known[1]
        return known[1]

    def _pages(self, rel: str, data: bytes) -> dict[str, Any]:
        self.loop.call_soon_threadsafe(lambda: self.job.live("reading", target=rel))
        reading = asyncio.run_coroutine_threadsafe(extract_isolated(rel.rsplit("/", 1)[-1], data, max_chars=DOCUMENT_CHARS), self.loop)
        while not reading.done():
            with contextlib.suppress(TimeoutError):
                reading.exception(0.2)
            if self.job.stopping or self.job.closing:
                reading.cancel()
                raise Stopped
        return reading.result()

    @staticmethod
    def _text(doc: dict[str, Any]) -> str:
        rows = []
        for page in doc["pages"]:
            if doc["kind"] in PAGED:
                rows.append(f"[{'Slide' if doc['kind'] == 'pptx' else 'Page'} {page['n']}]")
            for line in page["text"].split("\n"):
                rows += textwrap.wrap(line, DOCUMENT_LINE, expand_tabs=False, replace_whitespace=False, drop_whitespace=False,
                                      break_on_hyphens=False) if len(line) > DOCUMENT_LINE else [line]
        if doc.get("truncated"):
            rows.append("[The file goes on here, but no more of it can be read.]")
        return "\n".join(rows)


class Job:
    """One run: its data, the conversation with the model, and the events for the page."""

    def __init__(self, root: Path, data: dict[str, Any], history: list[dict[str, str]] | None = None) -> None:
        self.root = root
        self.data = data
        self.history = history or []
        self.log: Run | None = None
        self.task: asyncio.Task | None = None
        self.answer: Run | None = None  # the answer the model writes right now
        self.looked: set[str] = set()  # before the plan: the looks whose results are whole in the conversation
        self.read: Reader | None = None
        self.unfinished = False  # the last search has files left to read: asked again, it goes on
        self.stopping = False
        self.closing = False
        self.lock = asyncio.Lock()  # an action of the agent and a decision of the person never at the same time
        self._live = (0.0, "")

    # ---- Disk -------------------------------------------------------------------------------
    def save(self) -> None:
        write_json(self.root / "run.json", self.data, mode=0o600)

    def save_history(self) -> None:
        write_json(self.root / "history.json", self.history, mode=0o600)

    def texts(self, change: dict[str, Any]) -> dict[str, str | None]:
        found = read_json(self.root / f"change-{change['id']}.json")
        return found if isinstance(found, dict) else {"before": None, "after": None}

    # ---- Events -----------------------------------------------------------------------------
    def emit(self, event: str, data: dict[str, Any]) -> None:
        if self.log is not None:
            self.log.emit(event, data)

    def live(self, phase: str, **values: Any) -> None:
        """What happens right now, at most once a second."""
        now = time.monotonic()
        if phase != self._live[1] or now - self._live[0] >= LIVE_SECONDS:
            self._live = now, phase
            self.emit("live", {"phase": phase, **values})

    # ---- Changes ----------------------------------------------------------------------------
    @property
    def open(self) -> list[dict[str, Any]]:
        return [c for c in self.data["changes"] if c["state"] == "proposed"]

    def at(self, path: str) -> dict[str, Any] | None:
        """The open proposal that puts something at `path`."""
        return next((c for c in self.open if c["target"] == path), None)

    def origin(self, path: str) -> str | None:
        """The name this file had in the folder when the run began. None: the run made it."""
        for change in reversed(self.data["changes"]):
            if change["target"] == path and change["state"] in ("proposed", "written", "accepted"):
                path = change["source"]
                if path is None:
                    break
        return path

    def new_folder(self, path: str) -> bool:
        """Does an open proposal put something in this folder? It need not be on the disk yet."""
        return any(c["target"] and c["target"].startswith(path + "/") for c in self.open)

    def leaves(self, path: str) -> bool:
        return any(c["source"] == path and c["target"] != path for c in self.open)

    def overlay(self) -> dict[str, str | None]:
        """Contents as if every open proposal were accepted. None: nothing (more) to read there."""
        found: dict[str, str | None] = {}
        for change in self.open:
            if change["source"] != change["target"] and change["source"]:
                found[change["source"]] = None
            if change["target"]:
                found[change["target"]] = self.texts(change)["after"]
        return found

    def skip(self, path: str, why: str) -> None:
        rows = self.data["skipped"]
        if len(rows) < SKIPPED_MAX and not any(r["path"] == path for r in rows):
            rows.append({"path": path, "why": why})

    def opened(self, path: str) -> None:
        name = self.origin(path)
        rows = self.data.setdefault("opened", [])
        if name and name not in rows and len(rows) < OPENED_MAX:
            rows.append(name)
        if name in self.data.get("unreadable", ()):
            self.data["unreadable"].remove(name)

    def unreadable(self, folder: Folder, path: str, why: str) -> None:
        """A file that counted as one the agent can read, and is none."""
        name, change = self.origin(path), self.at(path)
        rows = self.data.setdefault("unreadable", [])
        if why not in _NOT_READABLE or not name or secret_name(name.rsplit("/", 1)[-1]) or name in rows or name in self.data.get("opened", ()):
            return
        here = change["source"] if change else path
        try:
            size = (folder.root / here).lstat().st_size
        except OSError:
            return
        if folder.use(here, size) in ("change", "read"):
            rows.append(name)

    # ---- Conversation -----------------------------------------------------------------------
    def say(self, text: str) -> None:
        """A message to the model. Roles alternate, so it joins one that has no answer yet."""
        if self.history and self.history[-1]["role"] == "user":
            self.history[-1]["content"] += "\n\n" + text
        else:
            self.history.append({"role": "user", "content": text})

    def heard(self, notes: Iterable[str], wish: bool = False) -> None:
        """What the person decided or (`wish`) wants; the model reads it with the next result."""
        self.data["wishes" if wish else "notes"] += list(notes)

    def take_notes(self) -> str:
        notes = [*self.data["notes"], *self.data["wishes"]]
        self.data |= {"notes": [], "wishes": []}
        return "".join(f"[{n}]\n" for n in notes) + ("\n" if notes else "")

    def condense(self, limit: int) -> None:
        """Shorten the older part of the conversation. In one go and well below the limit, because the part of the
        prompt before the first change does not have to be read again."""
        sizes = [text_tokens(m["content"]) + 16 for m in self.history]
        if sum(sizes) <= limit:
            return
        self.looked.clear()
        goal = int(limit * 0.6)
        for keep, short in ((6, 500), (2, 300)):
            for n in range(2, len(self.history) - keep):
                if sum(sizes) <= goal:
                    return
                text = self.history[n]["content"]
                if len(text) > short:
                    self.history[n]["content"] = text[:short].rstrip() + "\n… (shortened, look again if you need it)"
                    sizes[n] = text_tokens(self.history[n]["content"]) + 16
        while sum(sizes) > goal and len(self.history) > 8:
            del self.history[2:4], sizes[2:4]


class FolderAgent:
    def __init__(self, studio: Any) -> None:
        self.studio = studio
        self.root = studio.settings.data_path("agent")
        self.states = States(self.root)
        self._jobs: dict[str, Job] | None = None

    # ---- Runs -------------------------------------------------------------------------------
    @property
    def jobs(self) -> dict[str, Job]:
        """All kept runs, read on first use. One that was at work when Studio ended is stopped."""
        if self._jobs is None:
            self._jobs = {}
            for path in sorted((self.root / "runs").glob("*/run.json")):
                data = read_json(path)
                if not (_ID.fullmatch(path.parent.name) and self._usable(data, path.parent.name)):
                    log.warning("A run of the agent is not readable and stays out")
                    continue
                data.setdefault("last_change", max((c["id"] for c in data["changes"] if isinstance(c.get("id"), int)), default=0))
                if data["status"] in RUNNING:
                    data |= {"status": "stopped", "reason": ["agent.run.interrupted", {}]}
                self._jobs[data["id"]] = Job(path.parent, data)
        return self._jobs

    @staticmethod
    def _usable(data: Any, run_id: str) -> bool:
        return (isinstance(data, dict) and data.get("id") == run_id and data.get("rights") in ("read", "ask", "allow")
                and all(isinstance(data.get(k), str) for k in ("goal", "folder", "status", "created", "plan"))
                and all(isinstance(data.get(k), list) and all(isinstance(row, dict) for row in data[k])
                        for k in ("steps", "changes", "tasks", "skipped"))
                and all(isinstance(data.get(k), list) for k in ("notes", "wishes", "seen"))
                and (data.get("disk") is None or is_note(data["disk"]))
                and all(isinstance(data.get(k), int) for k in ("round", "rounds_max", "budget", "tokens", "read_tokens")))

    @property
    def working(self) -> Job | None:
        return next((job for job in self.jobs.values() if job.task is not None and not job.task.done()), None)

    def job(self, run_id: str) -> Job:
        found = self.jobs.get(run_id)
        if found is None:
            raise HTTPException(404, msg("agent.run.gone"))
        return found

    def _rules(self, job: Job) -> Folders:
        return self.studio.wissen.folders.own(job.data["folder"], job.data.get("disk"))

    def _folder(self, job: Job) -> Folder:
        return Folder(Path(job.data["folder"]), self._rules(job))

    async def chosen(self, raw: str, run: str | None) -> tuple[Folder, dict[str, Any] | None]:
        """The folder of a new run, with its drive. `run`: the folder was taken over from this one and stays on its drive. A path
        alone is a choice of the person: it means the drive that is there now."""
        job = self.jobs.get(run) if run else None
        if job and job.data["folder"] == raw:
            folder = self._folder(job)
            await asyncio.to_thread(folder.still_there)
            return folder, job.data.get("disk")
        folders = self.studio.wissen.folders
        root = await asyncio.to_thread(folders.check, raw)
        disk = await asyncio.to_thread(folders.disk, root)
        if run and disk:
            raise HTTPException(409, msg("agent.run.pick_again"))
        return Folder(root, folders.own(root, disk)), disk

    async def start(self, body: "Start") -> Job:
        self._free()
        folder, disk = await self.chosen(body.folder, body.run)
        if folder._own(folder.root):
            raise HTTPException(422, Refused("agent.file.studio", path=folder.folders.display(folder.root)).text())
        self._model_there()
        self._free()  # the checks above gave another window time to start one
        run_id = secrets.token_hex(6)
        job = Job(self.root / "runs" / run_id, {
            "id": run_id, "created": now_iso(), "ended": None, "goal": body.goal.strip(), "folder": folder.chosen, "disk": disk, "rights": body.rights,
            "plan_first": body.plan_first, "rounds_max": body.rounds, "round": 1, "status": "planning" if body.plan_first else "working",
            "plan": "", "tasks": [], "steps": [], "budget": STEPS_MAX, "tokens": 0, "read_tokens": 0, "changes": [], "last_change": 0, "report": None,
            "check": None, "reason": None, "skipped": [], "notes": [], "wishes": [], "seen": [], "files": None, "opened": [], "unreadable": [],
        })
        self._prune()
        self.jobs[run_id] = job
        job.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._go(job, self._begin(job))
        return job

    def _free(self) -> None:
        if self.working is not None:
            raise HTTPException(409, msg("agent.run.one"))

    def _model_there(self) -> None:
        try:
            self.studio.local_api.check_model([], 16)
        except local_api.ApiError as exc:
            raise HTTPException(exc.status, exc.message) from None

    def _prune(self) -> None:
        """Room for one more run: only the last ones stay; one with open proposals goes later than one without."""
        rows = sorted((j for j in self.jobs.values() if j.task is None or j.task.done()),
                      key=lambda j: (bool(j.open) or j.data["status"] == "plan", j.data["created"]))
        for job in rows[:max(0, len(self.jobs) + 1 - RUNS_KEPT)]:
            self.remove(job)

    def remove(self, job: Job) -> None:
        shutil.rmtree(job.root, ignore_errors=True)
        self.jobs.pop(job.data["id"], None)

    def _go(self, job: Job, work: Any) -> None:
        job.stopping = False
        job.log = Run(kind="agent")
        job.read = Reader(job)
        job.data["ended"] = None
        job.data["reason"] = None
        job.save()
        job.task = asyncio.create_task(self._guard(job, work), name="studio-agent")
        self._tell(job)

    def _tell(self, job: Job, ended: bool = False) -> None:
        """`ended`: the agent rests from now on, which is worth a notice."""
        self.studio.bus.publish("agent", {"id": job.data["id"], "status": job.data["status"], "ended": ended})

    async def _guard(self, job: Job, work: Any) -> None:
        """Whatever happens in a run ends as a state the person can read."""
        data = job.data
        try:
            await work
        except Stopped:
            data["status"] = "stopped"
        except asyncio.CancelledError:
            data |= {"status": "stopped", "reason": ["agent.run.interrupted", {}]}
            if not job.closing:
                raise
        except Broken as exc:
            data |= {"status": "failed", "reason": [exc.args[0], exc.args[1]]}
        except (local_api.ApiError, WissenError) as exc:
            data |= {"status": "failed", "reason": exc.message if isinstance(exc, local_api.ApiError) else str(exc.detail)}
        except Refused as exc:
            data |= {"status": "failed", "reason": _refused(exc)}
        except Exception as exc:  # noqa: BLE001
            log.exception("A run of the agent failed")
            data |= {"status": "failed", "reason": ["agent.run.failed", {"reason": type(exc).__name__}]}
        finally:
            job.read = None
            data["ended"] = now_iso()
            try:
                job.save()
                job.save_history()
            except OSError:
                log.exception("A run of the agent could not be saved")
            self._state(job)
            if job.log is not None:
                job.log.close()
            self._tell(job, ended=True)

    def busy(self) -> bool:
        """Is a run at work? Reads no kept runs for it."""
        return self._jobs is not None and self.working is not None

    async def shutdown(self) -> None:
        job = self.working if self._jobs is not None else None
        if job is not None and job.task is not None:
            job.closing = True
            job.task.cancel()
            await asyncio.wait({job.task}, timeout=5)

    def stop(self, job: Job) -> None:
        if job.task is not None and not job.task.done():
            job.stopping = True
            if job.answer is not None:
                job.answer.request_stop()

    # ---- The loop ---------------------------------------------------------------------------
    async def _begin(self, job: Job) -> None:
        folder = self._folder(job)
        job.data["files"] = await asyncio.to_thread(folder.survey, job.skip)
        around = await asyncio.to_thread(self._overview, job, folder)
        data = job.data
        look_first = data["plan_first"] and not data["plan"]
        text = f"Goal:\n{data['goal']}\n\nThe folder is called \"{folder.root.name}\". In it:\n{around}"
        if look_first:
            text += ("\n\nFirst make a plan. Look around with \"list\", \"search\" and \"read\" as far as you need it, "
                     "then answer with \"plan\". The person reads the plan and decides about it. No other action is possible before that.")
        elif data["rights"] != "read":
            text += "\n\nStart now. If it takes several steps, begin with \"tasks\"."
        else:
            text += "\n\nStart now."
        job.history = [{"role": "system", "content": system_prompt(data["rights"])}, {"role": "user", "content": text}]
        await (self._plan(job) if look_first else self._work(job))

    async def _plan(self, job: Job) -> None:
        job.data["status"] = "planning"
        self._state(job)
        job.looked = set()
        last, told, again = len(job.data["steps"]) + PLAN_STEPS_MAX, False, 0
        # One turn can take several steps. If it takes the last ones, one more turn comes with the hint.
        while (len(job.data["steps"]) < last or not told) and again < NOT_NOW_MAX:
            if len(job.data["steps"]) >= last - 2 and not told:
                told = True
                job.say("Answer with \"plan\" now.")
            action = await self._turn(job, (*LOOK, "plan"), "plan", job.looked)
            if action is None:
                again += 1
                continue
            if action.do == "plan":
                job.data["status"] = "plan"
                return
            again = 0
            if not job.unfinished:
                job.looked.add(action.same_as)
        raise Broken("agent.run.no_plan", {})

    async def _work(self, job: Job) -> None:
        data = job.data
        while True:
            for task in data["tasks"]:
                task.pop("unsure", None)
            data["status"] = "working"
            self._state(job)
            ended = await self._steps(job)
            data["status"] = "checking"
            self._state(job)
            verdict = await self._check(job)
            reached = verdict[0] if verdict else None
            if data["wishes"]:  # written during the check: as if it came right after it
                data |= {"round": 1, "check": None, "budget": len(data["steps"]) + STEPS_MAX}
                missing = f"A check found that the goal is not reached yet: {verdict[1]}\n" if verdict and not reached else ""
                job.say(job.take_notes() + missing + "Go on with that, then \"finish\" again.")
                continue
            data["check"] = {"reached": reached, "reason": verdict[1] if verdict else msg("agent.run.not_checked"), "round": data["round"]}
            if reached:
                left = verdict[2]
                for n, task in enumerate(data["tasks"], 1):
                    if left is not None:
                        task["state"] = "open" if n in left else "done"
                    elif task["state"] == "open":  # it never was in progress, and nobody looked for it
                        task["unsure"] = True
                    else:
                        task["state"] = "done"
            elif ended == "limit":
                data["reason"] = ["agent.run.limit", {"n": STEPS_MAX}]
            elif reached is False and data["round"] < data["rounds_max"]:
                data["round"] += 1
                job.say(f"A check found that the goal is not reached yet: {verdict[1]}\nGo on with what is missing, then \"finish\" again. "
                        "If it cannot be done, say so in the report.")
                continue
            elif reached is False:
                data["reason"] = ["agent.run.stuck", {}] if ended == "stuck" else ["agent.run.rounds", {"n": data["rounds_max"]}]
            data["status"] = "done"
            return

    async def _steps(self, job: Job) -> str:
        data = job.data
        allowed = (*LOOK, *(CHANGE if data["rights"] != "read" else ()), "tasks", "finish")
        last, again = "", 0
        told = len(data["steps"]) >= data["budget"]  # then nothing is left from the start, else see `_plan`
        while len(data["steps"]) < data["budget"] or not told:
            if data["budget"] - len(data["steps"]) <= 3 and not told:
                told = True
                job.say("Only a few steps are left. Finish with a report about what is done and what is missing.")
            action = await self._turn(job, allowed, "work", {last} if again and not job.unfinished else ())
            if action is None:
                again += 1
                if again >= SAME_MAX:
                    return "stuck"
                continue
            again = again + 1 if action.same_as == last and not job.unfinished else 1
            last = action.same_as
            if action.do == "finish":
                if not data["wishes"]:
                    return "finish"
                job.say(job.take_notes() + "Go on with that, then \"finish\" again.")  # written while the model wrote its report
        return "limit"

    async def _turn(self, job: Job, allowed: tuple[str, ...], phase: str, done: Collection[str] = ()) -> Action | None:
        """One action: ask the model, carry it out, write down the result. None: it is one of `done`."""
        job.condense(self._room()[1])
        tries: list[dict[str, str]] = []
        unclear = not_now = 0
        while True:
            began = time.monotonic()
            answer, tokens = await self._ask(job, [*job.history, *tries], Watch(allowed))
            try:
                action = parse(answer, allowed)
                break
            except EditError as exc:
                early = isinstance(exc, NotNow)
                unclear, not_now = unclear + (not early), not_now + early
                self._step(job, phase, "unclear", "", False, ["agent.step.not_now" if early else "agent.step.unclear", {}], f"{answer}\n\n{exc}", began, tokens)
                if unclear >= TRIES or not_now >= NOT_NOW_MAX:
                    raise Broken("agent.run.no_plan" if early and phase == "plan" else "agent.run.unclear", {}) from None
                tries += [{"role": "assistant", "content": _cut(answer, 1500) or "…"},
                          {"role": "user", "content": f"This cannot be used. {exc}\nAnswer with exactly one JSON action."}]
        repeated = action.same_as in done
        async with job.lock:
            if job.stopping:
                raise Stopped
            if repeated:
                ok, note, seen = False, ["agent.step.repeated", {}], (
                    "You already did exactly this. You have the result: it is in this conversation above. Answer with \"plan\" now, or look at "
                    "something else." if phase == "plan" else
                    "You did exactly this before, and the result is the same. Do something else, or \"finish\".")
            else:
                self._task(job, action)
                ok, note, seen = await self._do(job, action)
            job.history.append({"role": "assistant", "content": answer.strip()})
            if action.do not in ("plan", "finish"):
                job.say(job.take_notes() + seen)
            target = action.path
            if action.do == "search":
                target = str(action.args.get("text") or action.args.get("query") or action.args.get("pattern"))
            elif action.do == "rename":
                target += " → " + str(action.args.get("to") or action.args.get("new_path"))
            self._step(job, phase, action.do, target, ok, note, seen, began, tokens)
            job.save_history()
        return None if repeated else action

    def _step(self, job: Job, phase: str, tool: str, target: str, ok: bool, note: list[Any], result: str, began: float, tokens: int) -> None:
        steps = job.data["steps"]
        steps.append({"n": len(steps) + 1, "phase": phase, "tool": tool, "target": _cut(target, 300), "ok": ok, "note": note,
                      "result": _cut(result, RESULT_KEPT), "seconds": round(time.monotonic() - began, 1), "tokens": tokens, "at": now_iso()})
        job.save()
        job.emit("step", self._step_view(steps[-1]))
        self._state(job)

    def _task(self, job: Job, action: Action) -> None:
        """The task list follows the number the model gives; without one the first open task is the one in progress."""
        tasks = job.data["tasks"]
        try:
            now = int(action.args.get("task") or 0)
        except (TypeError, ValueError):
            now = 0
        if not tasks or action.do in ("plan", "tasks"):
            return
        if 1 <= now <= len(tasks):
            for n, task in enumerate(tasks, 1):
                if n == now:
                    task["state"] = "doing"
                elif task["state"] == "doing":
                    task["state"] = "done" if n < now else "open"
        elif not any(task["state"] == "doing" for task in tasks):
            first = next((task for task in tasks if task["state"] == "open"), None)
            if first is not None and action.do != "finish":
                first["state"] = "doing"

    def _room(self) -> tuple[int, int]:
        """(tokens for an answer, tokens for the conversation)"""
        limit = self.studio.llm.context_limit
        answer = min(ANSWER_TOKENS, limit // 4)
        return answer, min(CONTEXT_TOKENS, limit - answer - 64)

    async def _ask(self, job: Job, messages: list[dict[str, str]], watch: Watch | None = None) -> tuple[str, int]:
        """An answer of the chat model and its tokens. It waits for its turn like every other answer."""
        service, text, total = self.studio.local_api, "", 0
        need = estimate_tokens(sum(len(m["content"]) for m in messages))
        for _ in range(1 + CONTINUES):
            room = service.check_model([*messages, {"role": "assistant", "content": text}], self._room()[0], flexible=True)
            while True:
                if job.stopping:
                    raise Stopped
                try:
                    service.slot()
                    break
                except local_api.ApiError:
                    job.live("waiting", reason=msg("agent.run.waiting"))
                    await asyncio.sleep(1)
            service.active += 1
            run = job.answer = self.studio.assistant.start_api(
                messages, False, room, "praezise", kind="workflow", prefix=text,
                **({"cache": CacheUse("", prefix=True)} if need >= CACHE_FROM and not text else {}))
            complete, stats, written = False, {}, 0
            try:
                async for _seq, event, info in run.follow():
                    if event == "token" and not complete:
                        text += info["text"]
                        written += 1
                        if watch is not None and watch.feed(info["text"]):
                            complete = True
                            run.request_stop()
                        doing = (watch.action or {}) if watch else {}
                        job.live("writing", tokens=total + written, tool=doing.get("do"), target=str(doing.get("path") or "")[:300])
                    elif event == "waiting":
                        job.live("waiting", reason=info.get("reason"))
                    elif event == "loading":
                        job.live("loading", model=info.get("model"))
                    elif event == "error":
                        raise local_api._run_error(info)
                    elif event == "done":
                        stats = info.get("stats") or {}
            finally:
                if not run.finished:
                    run.request_stop()
                job.answer = None
                service.active -= 1
                self.studio.publish_status()
            total += int(stats.get("tokens") or written)
            job.data["tokens"] += int(stats.get("tokens") or written)
            job.data["read_tokens"] += int(stats.get("prompt_tokens") or 0)
            if complete:
                break
            if job.stopping or stats.get("finish_reason") == "stopped":
                raise Stopped
            if stats.get("finish_reason") != "length":
                break
        return text, total

    async def _check(self, job: Job) -> tuple[bool, str, list[int] | None] | None:
        """In a fresh context, so that the model does not only agree with itself. (reached, reason, tasks that were not done)"""
        data = job.data
        began = time.monotonic()
        parts = [f"Goal:\n{data['goal']}"]
        if data["plan"]:
            parts.append(f"Plan:\n{_cut(data['plan'], 3000)}")
        if data["rights"] != "read":
            parts.append("Changes:\n" + await asyncio.to_thread(self._changes_text, job))
        looked = [f"{s['tool']} {s['target']}".strip() for s in data["steps"] if s["tool"] in LOOK and s["ok"]]
        if looked:
            parts.append("What the assistant looked at:\n" + _cut("\n".join(dict.fromkeys(looked)), 2000))
        closed = [s["path"] for s in data["skipped"] if s["why"] in _CLOSED]
        if closed:
            parts.append("Files that cannot be read:\n" + _cut("\n".join(closed), 1000))
        parts.append(f"Report:\n{_cut(data['report'] or '(none)', 6000)}")
        if data["tasks"]:
            parts.insert(-1, "Tasks of the assistant:\n" + "\n".join(f"{n}. {task['title']}" for n, task in enumerate(data["tasks"], 1))
                         + "\n" + CHECK_TASKS)
        messages = [{"role": "system", "content": CHECK_PROMPT}, {"role": "user", "content": "\n\n".join(parts)}]
        room, total, verdict, answer = self._room()[1], 0, None, ""
        while estimate_tokens(len(messages[1]["content"]) + len(CHECK_PROMPT)) + 64 > room:
            messages[1]["content"] = messages[1]["content"][:len(messages[1]["content"]) * 3 // 4] + "\n… (shortened)"
        for _ in range(2):
            answer, tokens = await self._ask(job, messages)
            total += tokens
            verdict = parse_verdict(answer)
            if verdict is not None:
                break
        key = "agent.step.check_unclear" if verdict is None else "agent.step.reached" if verdict[0] else "agent.step.not_reached"
        self._step(job, "check", "check", "", verdict is not None, [key, {}], verdict[1] if verdict else answer, began, total)
        return verdict and (*verdict, open_tasks(answer, len(data["tasks"])))

    def _changes_text(self, job: Job) -> str:
        rows, left = [], CHECK_CHARS
        for change in job.data["changes"]:
            name = change["source"] or change["target"]
            head = {"create": f"New file {name}", "delete": f"{name} goes to the Trash", "edit": f"Changed: {name}",
                    "rename": f"{name} is now {change['target']}"}[change["kind"]]
            head += {"rejected": " (the person rejected this)", "stale": " (not written: the file had changed)"}.get(change["state"], "")
            texts = job.texts(change)
            body = ""
            if change["kind"] != "delete" and change["state"] != "rejected" and texts["after"] is not None and left > 200:
                body = texts["after"] if change["kind"] == "create" else difference(texts["before"] or "", texts["after"])
                body = "\n" + _cut(body, max(200, min(left, 6000)))
                left -= len(body)
            rows.append(head + body)
        return "\n\n".join(rows) or "(none)"

    # ---- Actions ----------------------------------------------------------------------------
    async def _do(self, job: Job, action: Action) -> tuple[bool, list[Any], str]:
        """(worked, note for the person, result for the model). Only here an action does something."""
        data = job.data
        job.unfinished = False
        if action.do in CHANGE and data["rights"] == "read":
            raise PermissionError(action.do)  # `_turn` lets no such action through; this is the last lock
        folder = self._folder(job)
        if action.do in (*LOOK, *CHANGE):
            await asyncio.to_thread(folder.still_there)  # also while a run rested; without the folder there is nothing to go on with
        try:
            if action.do == "plan":
                data["tasks"] = [{"title": t, "state": "open"} for t in tasks_in(action.args)]
                data["plan"] = plan_text([t["title"] for t in data["tasks"]], str(action.args.get("note") or "")[:2000])
                return True, ["agent.step.plan", {"n": len(data["tasks"])}], data["plan"]
            if action.do == "tasks":
                known = {t["title"].casefold(): t["state"] for t in data["tasks"]}
                data["tasks"] = [{"title": t, "state": known.get(t.casefold(), "open")} for t in tasks_in(action.args)]
                self._task(job, Action("list"))
                return True, ["agent.step.tasks", {"n": len(data["tasks"])}], "The task list is set. Go on with the first task."
            if action.do == "finish":
                args = action.args
                data["report"] = str(args.get("report") or args.get("text") or args.get("message") or "").strip()[:20_000]
                return True, ["agent.step.finish", {}], data["report"]
            if action.do in LOOK:
                return await asyncio.to_thread(getattr(self, "_" + action.do), job, folder, action)
            change = await asyncio.to_thread(self._propose, job, folder, action)
            if change is None:
                return True, ["agent.step.same", {}], "The file is already like this. Nothing changed."
            if data["rights"] == "allow":
                try:
                    problem = (await self._write(job, [(change, None)], "allow")).get(change["id"])
                except Refused as exc:
                    problem = exc
                if problem is not None:
                    data["changes"].remove(change)
                    raise problem
                return True, ["agent.step.written", {}], "Written." + self._where(change)
            return True, ["agent.step.proposed", {}], "Proposed. Go on as if it were done." + self._where(change)
        except Refused as exc:
            if exc.key in _CLOSED:
                job.skip(str(exc.values["path"]), exc.key)
            await asyncio.to_thread(job.unreadable, folder, str(exc.values.get("path") or ""), exc.key)
            return False, _refused(exc), f"Error: {exc}"
        except EditError as exc:
            return False, ["agent.step.no_fit", {}], f"Error, nothing was changed. {exc}"

    @staticmethod
    def _where(change: dict[str, Any]) -> str:
        return "" if change["kind"] in ("delete", "rename") else f" {change['added']} lines new, {change['removed']} lines gone."

    def _overview(self, job: Job, folder: Folder) -> str:
        folder.still_there()
        rows, more = [], False
        for name, _path, is_dir, size in folder.walk(depth=3):
            if len(rows) >= OVERVIEW:
                more = True
                break
            rows.append(name + "/" if is_dir else f"{name} ({self._about(folder, name, size)})")
        return "\n".join(rows) + ("\n… and more. Use \"list\" or \"search\"." if more else "") if rows else "(it is empty)"

    @staticmethod
    def _about(folder: Folder, name: str, size: int) -> str:
        use = folder.use(name, size)
        return _size(size) + {"change": "", "read": ", only read", "agent.file.cloud": ", only in the cloud"}.get(use, ", cannot be read")

    def _list(self, job: Job, folder: Folder, action: Action) -> tuple[bool, list[Any], str]:
        overlay, left_out = job.overlay(), []

        def note(path: str, why: str) -> None:
            job.skip(path, why)
            left_out.append(path.rsplit("/", 1)[-1])

        try:
            start, there = folder.path(action.path)
        except Refused:
            start, there = folder.path(action.path, new=True)[0], None
            if not job.new_folder(start):
                raise
        rows, n = [], 0
        for name, _path, is_dir, size in folder.walk(start, depth=1, note=note) if there is not None else ():
            n += 1
            if overlay.get(name, "") is None and not is_dir:
                rows.append(f"{name} (you proposed to delete or move it)")
            elif name in overlay:
                overlay.pop(name)
                rows.append(f"{name} (with your changes)")
            else:
                rows.append(name + "/" if is_dir else f"{name} ({self._about(folder, name, size)})")
            if len(rows) >= 250:
                rows.append("… and more")
                break
        prefix = start + "/" if start else ""
        new = [f"{name} (new, proposed by you)" for name in overlay if name.startswith(prefix) and self._created(job, name)]
        rows, n = rows + new, n + len(new)
        if left_out:
            rows.append(f"Closed for you: {', '.join(left_out[:20])}")
        return True, ["agent.step.list", {"n": n}], "\n".join(rows) or "(empty)"

    @staticmethod
    def _created(job: Job, name: str) -> bool:
        change = job.at(name)
        return change is not None and change["source"] != name

    def _search(self, job: Job, folder: Folder, action: Action) -> tuple[bool, list[Any], str]:
        text = str(action.args.get("text") or action.args.get("query") or action.args.get("pattern"))
        overlay, unread, until = job.overlay(), {}, time.monotonic() + SEARCH_DOCUMENTS_SECONDS

        def note(path: str, why: str) -> None:
            job.unreadable(folder, path, why)
            if why in (*_CLOSED[1:], "agent.file.denied", "agent.file.not_yet"):  # that keys stay closed is no news
                unread[path] = why
            if why not in ("agent.file.binary", "agent.file.not_yet"):
                job.skip(path, why)

        def document(rel: str) -> str:
            return job.read(folder, rel, until)

        for change in job.open:  # under its new name
            if change["binary"] and change["source"] and change["target"] and is_document(change["source"]):
                try:
                    overlay[change["target"]] = document(change["source"])
                except Refused as exc:
                    note(change["target"], exc.key)
        hits, files, early = folder.search(text, self._named(job, folder, action.path), overlay, note, document)
        rows, last = [], None
        for path, line, found in hits:
            if path != last:
                rows.append(path)
                last = path
            rows.append(f"  {line}: {found}")
        rest = [path for path, why in unread.items() if why == "agent.file.not_yet"]
        job.unfinished = bool(rest) and not early
        closed = [f"{path}: {_WHY.get(why, 'it cannot be read')}" for path, why in unread.items() if path not in rest]
        more = "\n… there may be more. Search for something rarer or in one folder." if early else ""
        if closed:
            more += "\nNot searched:\n" + "\n".join(closed[:20]) + (f"\n… and {len(closed) - 20} more files" if len(closed) > 20 else "")
        if job.unfinished:
            more += f"\n{len(rest)} files are not read yet, so they are not searched either. Do the same search again to go on with them."
        key = "agent.step.search_early" if early else "agent.step.search_rest" if rest else "agent.step.search_left" if closed else "agent.step.search"
        return True, [key, {"n": len(hits), "files": files, "left": len(rest or closed)}], (
            "\n".join(rows) + more if rows else f"Nothing found for \"{text[:200]}\"." + more)

    def _read(self, job: Job, folder: Folder, action: Action) -> tuple[bool, list[Any], str]:
        path, text, file = self._look(job, folder, action.path)
        job.opened(path)
        lines = lines_of(text)
        if lines and not lines[-1]:
            lines.pop()  # the line end of the last line
        if not lines:
            self._saw(job, path, text)
            return True, ["agent.step.empty", {}], f"{path} is empty."

        def number(*names: str) -> int | None:
            for name in names:
                try:
                    return int(action.args[name])
                except (KeyError, TypeError, ValueError):
                    pass
            return None

        first = min(max(1, number("from", "start", "offset", "start_line") or 1), len(lines))
        last = min(len(lines), max(first, number("to", "end", "end_line") or first + READ_LINES - 1), first + READ_LINES - 1)
        shown, size = [], 0
        for line in lines[first - 1:last]:
            line = line if len(line) <= READ_LINE_MAX else line[:READ_LINE_MAX] + " … (long line, cut here)"
            if shown and size + len(line) > min(READ_CHARS, self._room()[1]):
                break
            shown.append(line)
            size += len(line) + 1
        last = first + len(shown) - 1
        self._saw(job, path, text, first, next((n for n in range(first, last + 1) if len(lines[n - 1]) > READ_LINE_MAX), last + 1) - 1)
        more = f"\n\n({len(lines) - last} more lines: read on from {last + 1})" if last < len(lines) else ""
        guessed = file is not None and file.encoding == GUESSED
        return True, ["agent.step.read_guessed" if guessed else "agent.step.read", {"a": first, "b": last, "n": len(lines)}], (
            f"{path}, lines {first} to {last} of {len(lines)}:\n" + "\n".join(shown) + more)

    @staticmethod
    def _saw(job: Job, path: str, text: str, first: int = 1, last: int | None = None) -> None:
        """What the model knows of a file: [path, digest of the text, lines from the top]. Without `last` all of it."""
        rows, sha = job.data["seen"], digest(text.encode())
        until = next((row[2] for row in rows if row[:2] == [path, sha]), 0)
        last = text.count("\n") + 1 if last is None else last
        rows[:] = [*(row for row in rows if row[0] != path), [path, sha, max(until, last) if first <= until + 1 else until]]

    @staticmethod
    def _knows(job: Job, path: str, text: str) -> bool:
        sha = digest(text.encode())
        return any(row[:2] == [path, sha] and row[2] >= len(text.removesuffix("\n").split("\n")) for row in job.data["seen"])

    @staticmethod
    def _named(job: Job, folder: Folder, raw: str) -> str:
        """The path with the open proposals. A disk that ignores case finds the old file under its new spelling."""
        rel, _ = folder.path(raw, new=True)
        return next((c["target"] for c in job.open if c["source"] == rel != c["target"] and c["target"]
                     and _fold(c["target"]) == _fold(rel) and folder.path(c["target"], new=True)[0] == rel), rel)

    def _look(self, job: Job, folder: Folder, raw: str) -> tuple[str, str, Any]:
        """Like `_current`, also for a Word, Excel, PowerPoint or PDF file."""
        rel = self._named(job, folder, raw)
        change = job.at(rel)
        if change is None and not job.leaves(rel):
            rel, _ = folder.path(raw)
        source = rel if change is None else change["source"] if change["binary"] else None
        if source and is_document(source) and (change is not None or not job.leaves(rel)):
            return rel, job.read(folder, source), None
        return self._current(job, folder, raw)

    def _current(self, job: Job, folder: Folder, raw: str) -> tuple[str, str, Any]:
        """(path, text, file on the disk) with the open proposals of the agent. The file is None for a proposed text."""
        rel = self._named(job, folder, raw)
        change = job.at(rel)
        if change is not None:
            text = job.texts(change)["after"]
            if text is None:
                raise Refused("agent.file.no_text", path=rel)
            return rel, text, None
        if job.leaves(rel):
            raise Refused("agent.file.on_the_way", path=rel)
        rel, file = folder.load(raw)
        return rel, file.text, file

    # ---- Proposals --------------------------------------------------------------------------
    def _propose(self, job: Job, folder: Folder, action: Action) -> dict[str, Any] | None:
        """A new proposal, or the changed open one for the same file. None if there is nothing to change."""
        if action.do == "edit":
            rel, text, file = self._current(job, folder, action.path)
            after = apply_blocks(text, action.blocks)
            return self._edited(job, folder, rel, file, after)
        if action.do == "create":
            rel = self._named(job, folder, action.path)
            path = folder.root / rel
            if secret_name(path.name):
                raise Refused("agent.file.secret", path=rel)
            if not writable(rel):
                raise Refused("agent.file.only_text", path=rel)
            change = job.at(rel)
            if change is None and path.exists() and not job.leaves(rel):
                # a model that writes the whole file again; only if it knows what it replaces
                text, file = self._current(job, folder, rel)[1:]
                if not self._knows(job, rel, text) or len(text) > WHOLE_CHARS:
                    raise Refused("agent.file.exists_now", path=rel)
                return self._edited(job, folder, rel, file, action.content or "")
            if change is not None:
                return self._edited(job, folder, rel, None, action.content or "")
            if job.leaves(rel):
                raise Refused("agent.file.on_the_way", path=rel)
            return self._stage(job, None, None, rel, "", action.content or "", None)
        rel = self._named(job, folder, action.path)
        change = job.at(rel)
        if change is None:
            if job.leaves(rel):
                raise Refused("agent.file.on_the_way", path=rel)
            rel, path = folder.path(action.path)
            if action.do == "rename" and path.is_dir():
                raise Refused("agent.file.folder_name", path=rel)
            if secret_name(path.name):
                raise Refused("agent.file.secret", path=rel)
            sha = folder.sha(rel)
            try:
                before = after = folder.read(rel).text
            except Refused as exc:
                if exc.key not in ("agent.file.binary", "agent.file.too_big", "agent.file.read_only"):
                    raise
                before = after = None  # a picture or a film can be renamed and thrown away too
            source = rel
        else:
            texts = job.texts(change)
            before, after, source, sha = texts["before"], texts["after"], change["source"], change["sha"]
        if action.do == "delete":
            return self._stage(job, change, source, None, before, None if before is None else "", sha)
        to = action.args.get("to") or action.args.get("new_path")
        new = folder.target(to, source)
        if (folder.root / new).is_dir() or job.new_folder(new):
            new = folder.target("/".join([*folder.clean(to), rel.rsplit("/", 1)[-1]]), source)
        if secret_name(new.rsplit("/", 1)[-1]):
            raise Refused("agent.file.secret", path=new)
        if not writable(new) and Path(new).suffix.lower() != Path(rel).suffix.lower():
            raise Refused("agent.file.only_text", path=new)
        if new != rel and (job.at(new) is not None or new != source and folder.taken(new, source)):
            raise Refused("agent.file.exists", path=new)
        return self._stage(job, change, source, new, before, after, sha)

    def _edited(self, job: Job, folder: Folder, rel: str, file: Any, after: str) -> dict[str, Any] | None:
        change = job.at(rel)
        if change is not None:
            before = job.texts(change)["before"] or ""
            if change["source"] is not None:
                folder.load(change["source"])[1].encode(after, rel)  # are all characters possible there?
            return self._stage(job, change, change["source"], rel, before, after, change["sha"])
        file.encode(after, rel)
        return self._stage(job, None, rel, rel, file.text, after, file.sha)

    @staticmethod
    def _stage(job: Job, change: dict[str, Any] | None, source: str | None, target: str | None, before: str | None,
               after: str | None, sha: str | None) -> dict[str, Any] | None:
        rows = job.data["changes"]
        after = None if after is None else newlines(after)  # the page and `leave_out` count the same lines
        if source == target and before == after:  # also: a new file that is not wanted any more
            if change is not None:
                rows.remove(change)
                (job.root / f"change-{change['id']}.json").unlink(missing_ok=True)
            return None
        if change is not None and after == job.texts(change)["after"] and change["target"] == target:
            return None
        new = change is None
        if change is None:
            # never the number of a proposal that was withdrawn: a decision names the one the person saw
            job.data["last_change"] += 1
            change = {"id": job.data["last_change"], "rev": 0}
        added, removed = (0, 0) if before is None or after is None else counts(before, after)
        write_json(job.root / f"change-{change['id']}.json", {"before": before, "after": after}, mode=0o600)
        change |= {
            "rev": change["rev"] + 1, "source": source, "target": target, "sha": sha, "state": "proposed", "added": added, "removed": removed,
            "kind": "create" if source is None else "delete" if target is None else "edit" if source == target else "rename",
            "binary": before is None, "error": None, "point": None, "partial": False, "at": now_iso()}
        if new:
            rows.append(change)  # last: this runs in a thread, and a page may read the list right now
        return change

    async def _write(self, job: Job, picks: list[tuple[dict[str, Any], str | None]], kind: str) -> dict[int, Refused]:
        """Write proposals to the disk, together one restore point. The text of a pick replaces the proposed one."""
        folder = self._folder(job)
        reason = {"kind": kind, "run": job.data["id"], "goal": _cut(job.data["goal"], 200)}
        point, problems, texts = await asyncio.to_thread(self._write_now, job, folder, picks, reason)
        for change, chosen in picks:
            problem = problems.get(change["id"])
            if problem is None:
                before, after = texts[change["id"]]
                source, target = change["source"], change["target"]
                if target and after is not None and chosen is None and (source is None or self._knows(job, source, before or "")):
                    self._saw(job, target, after)
                change |= {"state": "written" if kind == "allow" else "accepted", "point": point, "error": None}
                if before is not None and after is not None:
                    change["added"], change["removed"] = counts(before, after)
            else:
                change |= {"state": "stale", "error": _refused(problem)}
        return problems

    def _write_now(self, job: Job, folder: Folder, picks: list[tuple[dict[str, Any], str | None]], reason: dict[str, Any]):
        writes, problems, texts = {}, {}, {}
        for change, chosen in picks:
            before, after = (job.texts(change)[k] for k in ("before", "after"))
            after = after if chosen is None else chosen
            source, target, sha = change["source"], change["target"], change["sha"]
            texts[change["id"]] = before, after
            try:
                if target is None:
                    writes[change["id"]] = Write(source, None, sha)
                elif source is None:
                    writes[change["id"]] = Write(target, NEW_FILE.encode(after or "", target), None)
                else:
                    data = None
                    if after != before:
                        file = folder.load(source)[1]
                        if file.sha != sha:
                            raise Refused("agent.state.changed", path=source)
                        data = file.encode(after or "", target)
                    writes[change["id"]] = Write(target, data, sha) if source == target else Write(target, data, None, source, sha)
            except Refused as exc:
                problems[change["id"]] = exc
            else:
                if chosen is not None:
                    write_json(job.root / f"change-{change['id']}.json", {"before": before, "after": after}, mode=0o600)
        point, failed = self.states.write_all(folder, list(writes.values()), reason) if writes else (None, {})
        for number, write in writes.items():
            if write.path in failed:
                problems[number] = failed[write.path]
        return point, problems, texts

    async def decide(self, job: Job, body: "Decision") -> None:
        """The person accepts or rejects proposals. `rev` is the version they looked at."""
        async with job.lock:
            changes = {c["id"]: c for c in job.data["changes"]}
            picks: list[tuple[dict[str, Any], str | None]] = []
            for pick in body.changes:
                change = changes.get(pick.id)
                if change is None or change["rev"] != pick.rev or change["state"] not in ("proposed", *(() if body.accept else ("stale",))):
                    raise HTTPException(409, msg("agent.run.changed"))
                chosen = None
                if body.accept and pick.leave_out:
                    texts = job.texts(change)
                    if texts["before"] is None or texts["after"] is None:
                        raise HTTPException(409, msg("agent.run.changed"))
                    try:
                        chosen = leave_out(texts["before"], texts["after"], pick.leave_out)
                    except ValueError:
                        raise HTTPException(409, msg("agent.run.changed")) from None
                picks.append((change, chosen))
            if not body.accept:
                for change, _ in picks:
                    change["state"] = "rejected"
                job.heard([f"The person rejected your proposal for {c['source'] or c['target']}. The file is unchanged." for c, _ in picks])
            else:
                try:
                    problems = await self._write(job, picks, "accept")
                except Refused as exc:  # the folder is not there right now: the proposals stay
                    raise HTTPException(409, exc.text()) from None
                for change, chosen in picks:
                    name = change["target"] or change["source"]
                    if change["id"] in problems:
                        job.heard([f"Your proposal for {name} was not written: {problems[change['id']]} Read the file again."])
                    elif chosen is not None:
                        change["partial"] = True
                        job.heard([f"The person accepted only some places of your proposal for {name}. Read the file again before you change it."])
                    else:
                        job.heard([f"The person accepted your proposal for {name}."])
            job.save()
            self._state(job)
        self._tell(job)

    # ---- The person goes on -----------------------------------------------------------------
    def plan(self, job: Job, body: "PlanAnswer") -> None:
        if job.data["status"] != "plan":
            raise HTTPException(409, msg("agent.run.no_plan_now"))
        if body.action == "discard":
            # without its plan the run makes a new one if the person lets it go on
            job.data |= {"status": "stopped", "ended": now_iso(), "plan": "", "tasks": []}
            job.save()
            self._tell(job)
            return
        self._free()
        self._model_there()
        self._load_history(job)
        text = (body.text or "").strip() or job.data["plan"]
        changed = text != job.data["plan"]
        job.data["plan"] = text
        job.data["tasks"] = [{"title": t, "state": "open"} for t in tasks_of(text)]
        job.data["budget"] = len(job.data["steps"]) + STEPS_MAX
        job.say(("The person changed the plan. Now it is:\n" + text if changed else "The person agrees to the plan.")
                + "\n\nCarry it out now, one action per answer.")
        job.data["status"] = "working"
        self._go(job, self._work(job))

    def go_on(self, job: Job, body: "GoOn") -> None:
        """Comments on proposals, or another wish. A run that is at work reads them with its next result."""
        text = body.text.strip()
        rows = [self._comment(job, c) for c in body.comments]
        running = job.task is not None and not job.task.done()
        if job.data["status"] == "plan":
            raise HTTPException(409, msg("agent.run.plan_open"))
        if running and not (text or rows):
            raise HTTPException(422, msg("agent.run.say_what"))
        said = []
        if rows:
            said.append("The person commented on your proposals. Change them accordingly with \"edit\":\n" + "\n".join(rows))
        if text:
            said.append(f"The person says: {text}")
        if not running:
            self._free()
            self._model_there()
        if text:
            job.data["goal"] = _cut(f"{job.data['goal']}\n\n{text}", 12_000)
        if running:
            job.heard(said, wish=True)
            job.save()
            self._state(job)
            return
        self._load_history(job)
        look_first = job.data["plan_first"] and not job.data["plan"]
        job.say(job.take_notes() + ("\n\n".join(said) or "Go on with the goal.")
                + ("\n\nLook around as far as you need it, then answer with \"plan\"." if look_first else
                   "\n\nWhen it is done, \"finish\" with a new report."))
        job.data |= {"status": "planning" if look_first else "working", "round": 1, "check": None,
                     "budget": len(job.data["steps"]) + STEPS_MAX}
        if job.history[0]["role"] != "system":
            self._go(job, self._begin(job))  # the conversation is not readable any more: from the start
        else:
            self._go(job, self._plan(job) if look_first else self._work(job))

    def _comment(self, job: Job, comment: "Comment") -> str:
        change = next((c for c in job.data["changes"] if c["id"] == comment.change), None)
        if change is None:
            raise HTTPException(409, msg("agent.run.changed"))
        lines = lines_of(job.texts(change)["after" if comment.side == "new" else "before"] or "")
        shown = lines[comment.line - 1].strip()[:200] if 0 < comment.line <= len(lines) else ""
        name = change["target"] or change["source"]
        where = f"line {comment.line}" + ("" if comment.side == "new" else " of the old text")
        return f"- {name}, {where} (\"{shown}\"): {' '.join(comment.text.split())}"

    @staticmethod
    def _load_history(job: Job) -> None:
        if job.history:
            return
        rows = read_json(job.root / "history.json")
        ok = isinstance(rows, list) and all(
            isinstance(m, dict) and m.get("role") in ("system", "user", "assistant") and isinstance(m.get("content"), str) for m in rows)
        job.history = rows if ok else []

    # ---- Views ------------------------------------------------------------------------------
    @staticmethod
    def _step_view(step: dict[str, Any]) -> dict[str, Any]:
        return {**step, "note": _localized(step["note"])}

    def head(self, job: Job) -> dict[str, Any]:
        """A run without its steps: for the list and for every change of state."""
        data, files, opened = job.data, job.data.get("files"), len(job.data.get("opened") or [])
        view = {k: v for k, v in data.items() if k not in ("steps", "notes", "wishes", "seen", "budget", "last_change", "unreadable", "disk")}
        return {
            **view, "folder_shown": self._rules(job).display(Path(data["folder"])),
            "folder_name": Path(data["folder"]).name, "reason": _localized(data["reason"]), "steps_n": len(data["steps"]),
            "active": job.task is not None and not job.task.done(), "waiting_wishes": len(data["wishes"]),
            "skipped": [{"path": s["path"], "why": s["why"].rsplit(".", 1)[-1]} for s in data["skipped"]],
            # files nobody can read come by the hundred: only the first ones have their names in `skipped`
            "skipped_more": max(0, (files or {}).get("none", 0) - len((files or {}).get("names", []))),
            "files": files and {k: files[k] for k in ("change", "read", "none", "more")}, "opened": opened,
            # a file the person added meanwhile can be opened too
            "readable": max(opened, files["change"] + files["read"] - len(data.get("unreadable") or [])) if files else 0,
            "changes": [{**{k: v for k, v in c.items() if k != "sha"}, "error": _localized(c["error"])} for c in data["changes"]],
        }

    def _state(self, job: Job) -> None:
        job.emit("state", self.head(job))

    def view(self, job: Job) -> dict[str, Any]:
        """`stream` and `seq`: from there the events go on."""
        live = job.log is not None and not job.log.closed
        return {**self.head(job), "steps": [self._step_view(s) for s in job.data["steps"]],
                "stream": job.log.id if live else None, "seq": job.log.last_seq if live else 0}

    def listing(self) -> list[dict[str, Any]]:
        keys = ("id", "created", "ended", "goal", "status", "rights", "folder", "folder_shown", "folder_name", "active", "steps_n")
        rows = sorted(self.jobs.values(), key=lambda j: j.data["created"], reverse=True)
        return [{**{k: head[k] for k in keys}, "open": len(job.open), "reached": (head["check"] or {}).get("reached")}
                for job in rows for head in [self.head(job)]]


class Start(BaseModel):
    folder: str = Field(min_length=1, max_length=4096)
    goal: str = Field(min_length=1, max_length=6000, pattern=r"\S")
    rights: Rights = "ask"
    plan_first: bool = True
    rounds: int = Field(default=3, ge=1, le=ROUNDS_MAX)
    run: str | None = Field(default=None, max_length=64)  # an earlier one the folder was taken over from, see `chosen`


class PlanAnswer(BaseModel):
    action: Literal["start", "discard"]
    text: str | None = Field(default=None, max_length=8000)


class Pick(BaseModel):
    id: int
    rev: int
    # places of the difference the person does not want: [from, to, new from, new to], lines counted from 0
    leave_out: list[tuple[int, int, int, int]] = Field(default_factory=list, max_length=5000)


class Decision(BaseModel):
    accept: bool
    changes: list[Pick] = Field(min_length=1, max_length=500)


class Comment(BaseModel):
    change: int
    line: int = Field(ge=1)
    side: Literal["new", "old"] = "new"
    text: str = Field(min_length=1, max_length=2000)


class GoOn(BaseModel):
    text: str = Field(default="", max_length=6000)
    comments: list[Comment] = Field(default_factory=list, max_length=50)


class Back(BaseModel):
    mark: str = Field(max_length=100)
    also: list[str] = Field(default_factory=list, max_length=500)


def register(app: FastAPI, studio: Any) -> FolderAgent:
    agent = FolderAgent(studio)
    runs = "/api/agent/runs"

    @app.get("/api/agent")
    async def agent_runs():
        return {"runs": agent.listing(), "rounds_max": ROUNDS_MAX, "steps_max": STEPS_MAX, "kept": RUNS_KEPT}

    @app.get("/api/agent/folder")
    async def agent_folder(path: str = Query(min_length=1, max_length=4096), run: str | None = Query(default=None, max_length=64)):
        """Before a run: what the agent could do with the files in there."""
        try:
            folder, _ = await agent.chosen(path, run)
            return await asyncio.to_thread(folder.survey)
        except Refused as exc:
            raise HTTPException(409, exc.text()) from None

    @app.post(runs, status_code=201)
    async def agent_start(body: Start):
        try:
            return agent.view(await agent.start(body))
        except Refused as exc:
            raise HTTPException(409, exc.text()) from None

    @app.get(runs + "/{run_id}")
    async def agent_run(run_id: str):
        return agent.view(agent.job(run_id))

    @app.delete(runs + "/{run_id}", status_code=204)
    async def agent_delete(run_id: str):
        job = agent.job(run_id)
        if job is agent.working:
            raise HTTPException(409, msg("agent.run.while_working"))
        async with job.lock:
            await asyncio.to_thread(agent.remove, job)
        studio.bus.publish("agent", {"id": run_id, "status": "deleted"})
        return Response(status_code=204)

    @app.get(runs + "/{run_id}/events")
    async def agent_events(run_id: str, stream: str = Query(max_length=40), after: int = Query(default=0, ge=0)):
        job = agent.job(run_id)
        if job.log is None or job.log.id != stream:
            raise HTTPException(404, msg("agent.run.gone"))
        return EventSourceResponse(studio.assistant.stream(job.log, stop_on_disconnect=False, after=after), ping=15,
                                   headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post(runs + "/{run_id}/plan")
    async def agent_plan(run_id: str, body: PlanAnswer):
        job = agent.job(run_id)
        agent.plan(job, body)
        return agent.view(job)

    @app.post(runs + "/{run_id}/stop")
    async def agent_stop(run_id: str):
        job = agent.job(run_id)
        agent.stop(job)
        return agent.view(job)

    @app.post(runs + "/{run_id}/continue")
    async def agent_continue(run_id: str, body: GoOn):
        job = agent.job(run_id)
        async with job.lock:
            agent.go_on(job, body)
        return agent.view(job)

    @app.get(runs + "/{run_id}/changes/{change_id}")
    async def agent_change(run_id: str, change_id: int):
        job = agent.job(run_id)
        change = next((c for c in job.data["changes"] if c["id"] == change_id), None)
        if change is None:
            raise HTTPException(404, msg("agent.run.changed"))
        return {"id": change_id, "rev": change["rev"], **job.texts(change)}

    @app.post(runs + "/{run_id}/decide")
    async def agent_decide(run_id: str, body: Decision):
        job = agent.job(run_id)
        await agent.decide(job, body)
        return agent.view(job)

    def folder_of(point: str) -> Folder:
        return agent.states.folder_of(point, studio.wissen.folders)

    def shown(problems: dict[str, Refused]) -> dict[str, str]:
        return {path: problem.text() for path, problem in problems.items()}

    @app.get("/api/agent/states")
    async def agent_states():
        rows = await asyncio.to_thread(agent.states.listing)

        def view(row: dict[str, Any]) -> dict[str, Any]:
            rules = studio.wissen.folders.own(row["folder"], row.pop("disk", None))
            return {**row, "folder_shown": rules.display(Path(row["folder"]))}

        return {"states": [view(row) for row in rows]}

    @app.get("/api/agent/states/{point}")
    async def agent_state(point: str):
        try:
            return await asyncio.to_thread(lambda: agent.states.preview(folder_of(point), point))
        except Refused as exc:
            raise HTTPException(404, exc.text()) from None

    @app.post("/api/agent/states/{point}/restore")
    async def agent_restore(point: str, body: Back):
        try:
            done, problems = await asyncio.to_thread(lambda: agent.states.restore(folder_of(point), point, body.mark, body.also))
        except Refused as exc:
            raise HTTPException(409, exc.text()) from None
        return {"id": done, "problems": shown(problems)}

    @app.delete("/api/agent/states", status_code=204)
    async def agent_drop_states():
        await asyncio.to_thread(agent.states.drop_all)
        return Response(status_code=204)

    return agent
