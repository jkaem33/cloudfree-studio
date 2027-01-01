"""Every write of the folder agent, and the way back to each earlier state.

`write_all` is the only place that changes files outside Studio. Before it writes, it checks that each file is still
the one the person saw, and keeps a copy. Together with the note about them that is a restore point:

    data/agent/states/<time>.json   {id, at, folder, reason, files: [{path, before, after, kind, from, traits}]}
    data/agent/copies/<sha256>        the content of a file before a change
    data/agent/traits/<name>          its rights, tags and date of creation: an empty file that has them (macOS, Linux)

"Back to before point n" takes, for every file changed in n or later, its content before the first of these changes.
A file that somebody else changed in the meantime is shown as such and only replaced if the person says so.
Going back is written the same way, so it is a restore point too. Removing a file means the Trash.
"""

from __future__ import annotations

import contextlib
import errno
import itertools
import logging
import os
import re
import secrets
import stat
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Collection, Iterable, Mapping, Sequence

from . import i18n, platform_support
from .agent_files import Folder, Refused, decode, digest
from .folder_drives import is_note
from .knowledge import Folders, _fold
from .storage import now_iso, read_json, replace, write_json

log = logging.getLogger("studio.agent")

POINTS_MAX = 200
COPIES_MAX_BYTES = 300_000_000
# Larger files (films, archives) are only renamed or moved to the Trash: no copy
COPY_MAX_BYTES = 20_000_000
_ID = re.compile(r"\d{13}")
_SHA = re.compile(r"[0-9a-f]{64}")
_TRAITS = re.compile(r"\.[0-9a-f]{16}")

i18n.register({
    "agent.state.changed": {
        "en": "{path} was changed by somebody else in the meantime. Nothing was written.",
        "de": "{path} hat inzwischen jemand anders geändert. Es wurde nichts geschrieben."},
    "agent.state.no_copy": {
        "en": "No copy of {path} could be kept ({reason}), so nothing was written.",
        "de": "Von {path} ließ sich keine Kopie aufheben ({reason}), deshalb wurde nichts geschrieben."},
    "agent.state.gone": {"en": "This state is not there any more.", "de": "Diesen Stand gibt es nicht mehr."},
    "agent.state.moved_on": {
        "en": "The files changed since you looked at the differences. Look at them again.",
        "de": "Die Dateien haben sich geändert, seit du die Unterschiede angesehen hast. Sieh sie dir noch einmal an."},
    "agent.state.copy_lost": {
        "en": "There is no copy of {path} here. If the agent deleted it, it is still in the Trash.",
        "de": "Von {path} gibt es hier keine Kopie. Hat der Agent die Datei gelöscht, liegt sie noch im Papierkorb."},
    "agent.state.only_here": {
        "en": "{path} stays as it is: its content belongs to a file that you leave out.",
        "de": "{path} bleibt, wie es ist: Der Inhalt gehört zu einer Datei, die du auslässt."},
})


@dataclass
class Write:
    """One file: `data` None moves it to the Trash. `expect` is the digest it must have now, None: it must not be there.
    With `source` the file moves here from there, where it must have `expect_source`; then `data` None keeps its content,
    and what is here now (`expect`) goes to the Trash.
    `traits`: an earlier state comes back, and this was kept of its rights and tags ("": nothing)."""

    path: str
    data: bytes | None
    expect: str | None
    source: str | None = None
    expect_source: str | None = None
    traits: str | None = None


def _traits_size(path: Path) -> int:
    try:
        with open(path, "rb") as f:
            return platform_support.traits_size(f.fileno())
    except OSError:
        return 0


class States:
    def __init__(self, root: Path) -> None:
        self.points_dir = root / "states"
        self.copies_dir = root / "copies"
        self.traits_dir = root / "traits"
        self._lock = threading.Lock()  # one write at a time, whichever window or run asks

    # ---- Writing ----------------------------------------------------------------------------
    def write_all(self, folder: Folder, writes: Sequence[Write], reason: dict[str, Any]) -> tuple[str | None, dict[str, Refused]]:
        """(id of the restore point, what could not be written). The other files are written all the same."""
        problems: dict[str, Refused] = {}
        with self._lock:
            folder.still_there()
            files, todo = [], []
            planned: dict[str, tuple[str | None, str]] = {}
            # What goes and what moves comes first: on a disk that ignores case, "a.txt" needs the place of "A.txt"
            for write in sorted(writes, key=lambda one: 1 if one.source is not None else 0 if one.data is None else 2):
                try:
                    rows = self._keep(folder, write, planned)
                except Refused as exc:
                    problems[write.path] = exc
                    continue
                except OSError as exc:
                    problems[write.path] = Refused("agent.state.no_copy", path=write.path, reason=exc.strerror or type(exc).__name__)
                    continue
                files += rows
                todo.append((write, rows))
                if write.source is not None:
                    planned[write.path] = rows[0]["after"], planned.get(write.source, ("", write.source))[1]
                    planned[write.source] = None, ""
                else:
                    planned[write.path] = rows[0]["after"], write.path
            if not todo:
                return None, problems
            point = {"id": self._next(), "at": now_iso(), "folder": str(folder.root), "disk": folder.folders.disk(folder.root),
                     "reason": reason, "files": files}
            note = self.points_dir / f"{point['id']}.json"
            try:
                write_json(note, point, mode=0o600)
            except OSError as exc:
                return None, {**problems, **{w.path: Refused("agent.state.no_copy", path=w.path, reason=exc.strerror or "") for w, _ in todo}}
            for write, rows in todo:
                try:
                    self._check(folder, write)  # once more: the files before it took their time
                    self._write(folder, write)
                except Refused as exc:
                    problems[write.path] = exc
                except OSError as exc:
                    log.warning("The agent could not write a file: %s", type(exc).__name__)
                    problems[write.path] = Refused("agent.file.denied", path=write.path, reason=exc.strerror or type(exc).__name__)
                else:
                    continue
                point["files"] = [row for row in point["files"] if row not in rows]
            point["files"] = self._direct(point["files"])
            try:
                if not point["files"]:
                    note.unlink(missing_ok=True)
                    return None, problems
                if len(point["files"]) < len(files):
                    write_json(note, point, mode=0o600)
                self._prune()
            except OSError:
                log.exception("Old states of the agent could not be cleaned up")
            return point["id"], problems

    @staticmethod
    def _direct(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Without the names a file had only in between (`_in_turn`)."""
        between = {row["path"]: row["from"] for row in rows if row["kind"] == "rename" and row["before"] is None}
        between = {path: source for path, source in between.items() if [r["after"] for r in rows if r["path"] == path][-1] is None}
        return [{**row, "from": between[row["from"]]} if row.get("from") in between else row for row in rows if row["path"] not in between]

    @staticmethod
    def _check(folder: Folder, write: Write, planned: Mapping[str, tuple[str | None, str]] = MappingProxyType({})) -> None:
        """The files are still as the person saw them. `planned`: {path: (digest, where that file is now)}, what the writes
        before this one will have done by then."""
        shown = folder.path(write.path, new=True)[0] if write.expect is None else write.path
        if shown in planned:
            now = planned[shown][0]
        else:
            now = None if write.source is not None and not folder.taken(write.path, write.source) else folder.sha(write.path)
        if now != write.expect:
            raise Refused("agent.state.changed" if write.expect or now is None else "agent.file.exists", path=write.path)
        if write.source is not None and (planned[write.source][0] if write.source in planned else folder.sha(write.source)) != write.expect_source:
            raise Refused("agent.state.changed", path=write.source)

    def _keep(self, folder: Folder, write: Write, planned: Mapping[str, tuple[str | None, str]]) -> list[dict[str, Any]]:
        """Check that the files are as expected, and keep their content. The rows for the restore point."""
        self._check(folder, write, planned)
        now = write.expect
        after = digest(write.data) if write.data is not None else write.expect_source if write.source is not None else None
        kind = "remove" if after is None else "edit" if now else "create"
        rows = [{"path": write.path, "before": self._copy(folder, write.path, now), "after": after, "kind": kind,
                 "traits": self._traits(folder, write.path) if now else None}]
        if write.source is not None:
            source = planned.get(write.source, ("", write.source))[1]
            rows[0] |= {"kind": "rename", "from": write.source}
            before = write.expect_source if after == write.expect_source else self._copy(folder, source, write.expect_source)
            rows.append({"path": write.source, "before": before, "after": None, "kind": "moved", "traits": self._traits(folder, source)})
        return rows

    def _copy(self, folder: Folder, rel: str, sha: str | None) -> str | None:
        if sha is None:
            return None
        target = self.copies_dir / sha
        if self._data(sha) is not None:
            return sha
        with folder.open(folder.path(rel)[0]) as f:
            data = f.read(COPY_MAX_BYTES + 1)
        if len(data) > COPY_MAX_BYTES:
            return sha
        if digest(data) != sha:
            raise Refused("agent.state.changed", path=rel)
        self.copies_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".copy-", suffix=".tmp", dir=self.copies_dir)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return sha

    def _traits(self, folder: Folder, rel: str) -> str | None:
        """Keep what belongs to a file besides its text, for the case that it has to be made again. Not at the copy: files
        with the same text share that. None: not possible here, then the file comes back readable only for the person."""
        if platform_support.IS_WINDOWS:
            return None
        kept = self.traits_dir / f".{secrets.token_hex(8)}"  # hidden: a Mac would find it by the tag of the file
        try:
            self.traits_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            with folder.open(folder.path(rel)[0]) as old, open(kept, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as new:
                if platform_support.traits_size(old.fileno()) > COPY_MAX_BYTES:
                    raise OSError(errno.EFBIG, "too large")
                platform_support.keep_traits(old.fileno(), new.fileno())
                before, now = (stat.S_IMODE(os.fstat(f.fileno()).st_mode) for f in (old, new))
            if not now & ~before:
                return kept.name  # else: a drive without rights, where every file looks open to everybody
        except OSError as exc:
            log.warning("The rights and tags of a file could not be kept: %s", type(exc).__name__)
        self._forget(kept)
        return None

    def _drop_traits(self, needed: Collection[str] = ()) -> None:
        for path in self.traits_dir.glob("*"):
            if path.name not in needed:
                self._forget(path)

    @staticmethod
    def _forget(path: Path) -> None:
        """An empty file with the traits of another one, whose access list can also forbid to delete it."""
        with contextlib.suppress(OSError):
            try:
                path.unlink(missing_ok=True)
            except PermissionError:
                with open(path, "rb") as f:
                    platform_support.close_to_others(f.fileno())
                path.unlink()

    def _data(self, sha: str) -> bytes | None:
        try:
            data = (self.copies_dir / sha).read_bytes() if _SHA.fullmatch(sha) else b""
        except OSError:
            return None
        return data if digest(data) == sha else None

    def _write(self, folder: Folder, write: Write) -> None:
        old, sha = (write.path, write.expect) if write.source is None else (write.source, write.expect_source)
        like = None if write.traits is None else self.traits_dir / (write.traits or "none")  # there is no "none"
        if write.data is not None and sha not in (None, digest(write.data)) and self._data(sha) is None:
            if platform_support.IS_WINDOWS:  # an open file could not go
                folder.trash(old)
                folder.write(write.path, write.data, like)
            else:
                with folder.open(folder.path(old)[0]) as gone:
                    folder.trash(old)  # too large for a copy: the Trash keeps it
                    folder.write(write.path, write.data, like, gone.fileno())
        elif write.source is not None and write.expect is not None:
            if platform_support.IS_WINDOWS:
                folder.trash(write.path)
                folder.rename(write.source, write.path)
            else:
                with folder.open(folder.path(write.path)[0]) as gone:
                    folder.trash(write.path)
                    folder.rename(write.source, write.path)
                    folder.narrow(write.path, gone.fileno())
                if write.traits:
                    folder.narrow(write.path, like)
        elif write.source is not None:
            folder.rename(write.source, write.path)
            if write.data is not None and digest(write.data) != write.expect_source:
                try:
                    folder.write(write.path, write.data, like)
                except BaseException:
                    folder.rename(write.path, write.source)  # all or nothing
                    raise
            elif write.traits:
                folder.narrow(write.path, like)
        elif write.data is None:
            folder.trash(write.path)
        else:
            folder.write(write.path, write.data, like)

    # ---- Points -----------------------------------------------------------------------------
    def _ids(self) -> list[str]:
        return sorted(p.stem for p in self.points_dir.glob("*.json") if _ID.fullmatch(p.stem)) if self.points_dir.is_dir() else []

    def _next(self) -> str:
        """The time in milliseconds, so that a number never comes back, not even after `drop_all`."""
        return f"{max(int(time.time() * 1000), int((self._ids() or ['0'])[-1]) + 1):013d}"

    def _point(self, pid: str) -> dict[str, Any] | None:
        point = read_json(self.points_dir / f"{pid}.json") if _ID.fullmatch(pid) else None
        ok = isinstance(point, dict) and isinstance(point.get("folder"), str) and isinstance(point.get("files"), list) and (
            point.get("disk") is None or is_note(point["disk"])) and all(
            isinstance(f, dict) and isinstance(f.get("path"), str) and all(
                f.get(k) is None or isinstance(f[k], str) and form.fullmatch(f[k])
                for k, form in (("before", _SHA), ("after", _SHA), ("traits", _TRAITS))) for f in point["files"])
        return point if ok else None

    def listing(self) -> list[dict[str, Any]]:
        """Newest first."""
        found = (self._point(pid) for pid in reversed(self._ids()))
        return [{**p, "files": [{k: f[k] for k in ("path", "kind", "from") if k in f} for f in p["files"] if f.get("kind") != "moved"]}
                for p in found if p]

    def folder_of(self, pid: str, folders: Folders) -> Folder:
        point = self._point(pid)
        if point is None:
            raise Refused("agent.state.gone")
        return Folder(Path(point["folder"]), folders.own(point["folder"], point.get("disk")))

    @staticmethod
    def _in(folder: Folder, point: dict[str, Any]) -> bool:
        """Was it this folder? Another drive can have had its place, and its own drive another letter."""
        there = folder.folders.own(point["folder"], point.get("disk")).allowed({"pfad": point["folder"]})
        return there is not None and _fold(there) == _fold(folder.root)

    def _targets(self, folder: Folder, pid: str) -> list[dict[str, Any]]:
        """What going back changes: [{path, now, target, changed, traits}]. `changed`: not as the last write left it."""
        if self._point(pid) is None:
            raise Refused("agent.state.gone")
        first: dict[str, dict[str, Any]] = {}
        last: dict[str, str | None] = {}
        for other in self._ids():
            point = self._point(other) if other >= pid else None
            if point is None or not self._in(folder, point):
                continue
            for f in point["files"]:
                first.setdefault(f["path"], f)
                last[f["path"]] = f["after"]
        rows = []
        for path, was in first.items():
            target = was["before"]
            try:
                # after a new spelling only (readme.md → README.md), a disk that ignores case finds the file under both names
                shown = folder.path(path, new=True)[0]
                now = None if shown != path and shown in first else folder.sha(path)
            except Refused:  # a folder or a link has this name now
                now = "?"
            if now != target:
                rows.append({"path": path, "now": now, "target": target, "changed": now != last[path], "traits": was.get("traits") or ""})
        return rows

    def _names_back(self, rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """{earlier name: the row of the name now} of renamed files. They move back, without an entry in the Trash.
        The content says what belongs together. What is left can be a new spelling of a file that changed since.
        A file without a copy moves back also if its earlier name is taken now, or if another file wants the name it has now."""
        rows = sorted(rows, key=lambda row: row["target"] is None)  # `pop` takes a name first that nobody wants
        here = {row["now"] for row in rows}
        only = {row["target"] for row in rows if row["target"] in here and self._data(row["target"] or "") is None} - {None}
        back: dict[str, dict[str, Any]] = {}
        for alike in (lambda sha, path: (sha, _fold(path)), lambda sha, path: sha, lambda sha, path: _fold(path)):
            used = {row["path"] for row in back.values()}
            spare: dict[Any, list[dict[str, Any]]] = {}
            for row in rows:
                if row["now"] not in (None, "?") and row["path"] not in used and (row["target"] is None or row["now"] in only):
                    spare.setdefault(alike(row["now"], row["path"]), []).append(row)
            for row in rows:
                if row["path"] in back or row["target"] is None or row["now"] is not None and row["target"] not in only:
                    continue
                found = spare.get(alike(row["target"], row["path"]))
                # by its name alone only what is not wanted anywhere
                if found and (found[-1]["now"] == row["target"] or row["now"] is None and found[-1]["target"] is None):
                    back[row["path"]] = found.pop()
        return back

    @staticmethod
    def _in_turn(folder: Folder, moves: list[Write]) -> list[Write]:
        """Files that take each other's names, in an order in which every name is free. In a circle, one goes aside first."""
        done: list[Write] = []
        names = {_fold(name) for write in moves for name in (write.path, write.source or "")}
        while moves:
            taken = {_fold(write.source or ""): write for write in moves}
            free = [w for w in moves if taken.get(_fold(w.path), w) is w]
            if not free:
                write = taken[_fold(moves[0].path)]
                stem, dot, suffix = (write.source or "").rpartition(".")
                if not stem or "/" in suffix:
                    stem, dot, suffix = write.source or "", "", ""
                aside = next(name for n in itertools.count(2) if _fold(name := f"{stem} ({n}){dot}{suffix}") not in names and not folder.taken(name))
                names.add(_fold(aside))
                done.append(Write(aside, None, None, write.source, write.expect_source))
                write.source = aside
            done += free
            moves = [w for w in moves if w not in free]
        return done

    def _content(self, folder: Folder, rows: Iterable[dict[str, Any]], sha: str) -> bytes | None:
        """The kept copy of an earlier content. A file that was only renamed has none, so then from the file that has it now."""
        data = self._data(sha)
        holder = next((row["path"] for row in rows if row["now"] == sha), None) if data is None else None
        if holder is None:
            return data
        try:
            with folder.open(folder.path(holder)[0]) as f:
                data = f.read(COPY_MAX_BYTES + 1)
        except (OSError, Refused):
            return None
        return data if digest(data) == sha else None

    @staticmethod
    def _mark(rows: Iterable[dict[str, Any]]) -> str:
        return digest(repr([(r["path"], r["now"], r["target"]) for r in rows]).encode("utf-8", "surrogatepass"))

    def preview(self, folder: Folder, pid: str) -> dict[str, Any]:
        """The differences before going back. `mark` stands for exactly what is shown here."""
        folder.still_there()
        rows = self._targets(folder, pid)
        files = []
        back = self._names_back(rows)
        used = {row["path"] for row in back.values()}
        for row in rows:
            now = back.get(row["path"])
            if now is not None and row["now"] is not None and row["path"] not in used:
                used.discard(now["path"])  # takes the place of another file: shown are both
        for row in rows:
            if row["path"] in used and row["target"] is None:
                continue  # shown with the name it gets back
            old = new = data = None
            now = back.get(row["path"])
            source = now["path"] if now and now["path"] in used else None
            same = now is not None and now["now"] == row["target"]
            try:
                old = folder.load(source or row["path"])[1].text if row["now"] or source else ""
            except Refused:
                pass  # no text any more: the page says so
            if row["target"] is None:
                new = ""
            elif same and source:
                new = old
            elif (data := self._content(folder, rows, row["target"])) is not None:
                try:
                    new = decode(data, row["path"]).text
                except Refused:
                    pass
            files.append({"path": row["path"], "before": old, "after": new, "changed": row["changed"] or now is not None and now["changed"],
                          **({"from": source} if source else {}),
                          "kind": "rename" if source else "create" if row["now"] is None else "remove" if row["target"] is None else "edit",
                          "lost": not same and row["target"] is not None and data is None})
        return {"id": pid, "mark": self._mark(rows), "files": files}

    def restore(self, folder: Folder, pid: str, mark: str, also: Sequence[str] = ()) -> tuple[str | None, dict[str, Refused]]:
        """Go back to the state before the point. `also`: files that somebody else changed and that go back all the same."""
        rows = self._targets(folder, pid)
        if self._mark(rows) != mark:
            raise Refused("agent.state.moved_on")
        problems: dict[str, Refused] = {}
        writes: list[Write] = []
        back = self._names_back(rows)
        used = {row["path"] for row in back.values()}
        out = {row["path"] for row in rows if (row["changed"] or back.get(row["path"], row)["changed"]) and row["path"] not in also}
        stay = set(out)
        wanted = {row["path"] for row in rows if row["target"] is not None}
        # what belongs to a name that is left out is nowhere else, and a file that is left out does not get another name
        while more := {one for path, now in back.items() for one, other in ((now["path"], path), (path, now["path"]))
                       if other in stay and (one == now["path"] or other in wanted)} - stay:
            stay |= more
        for row in rows:
            now = back.get(row["path"])
            if row["path"] in stay:
                if row["path"] not in out and row["target"] is not None:
                    problems[row["path"]] = Refused("agent.state.only_here", path=row["path"])
                continue
            if row["path"] in used and row["target"] is None:
                continue
            data = None
            if row["target"] is not None and not (now is not None and now["now"] == row["target"]):
                data = self._content(folder, rows, row["target"])
                if data is None:
                    problems[row["path"]] = Refused("agent.state.copy_lost", path=row["path"])
                    continue
            source = (now["path"], now["now"]) if now else (None, None)
            writes.append(Write(row["path"], data, None if row["path"] in used else row["now"], *source, row["traits"]))
        moves = self._in_turn(folder, [w for w in writes if w.source is not None])
        writes = [w for w in writes if w.source is None] + moves
        at = (self._point(pid) or {}).get("at")
        done, failed = self.write_all(folder, writes, {"kind": "back", "to": at}) if writes else (None, {})
        return done, {**problems, **failed}

    def drop_all(self) -> None:
        """The person deletes all kept copies. The files themselves stay as they are."""
        with self._lock:
            for path in [*self.points_dir.glob("*.json"), *self.copies_dir.glob("*")]:
                path.unlink(missing_ok=True)
            self._drop_traits()

    def _prune(self) -> None:
        """The oldest points go first, then the copies nobody needs any more."""
        ids = self._ids()
        needs = {pid: {f[k] for f in (self._point(pid) or {"files": []})["files"] for k in ("before", "traits") if f.get(k)} for pid in ids}
        sizes = {p.name: p.stat().st_size for p in self.copies_dir.glob("*") if p.is_file()} if self.copies_dir.is_dir() else {}
        more = {p.name: _traits_size(p) for p in self.traits_dir.glob("*")}

        def size() -> int:
            return sum(sizes.get(name, 0) + more.get(name, 0) for name in set().union(*needs.values()))

        while len(needs) > 1 and (len(needs) > POINTS_MAX or size() > COPIES_MAX_BYTES):
            pid = min(needs)
            del needs[pid]
            (self.points_dir / f"{pid}.json").unlink(missing_ok=True)
        used = set().union(*needs.values()) if needs else set()
        for name in sizes.keys() - used:
            (self.copies_dir / name).unlink(missing_ok=True)
        self._drop_traits(used)
