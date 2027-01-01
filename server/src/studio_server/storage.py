"""Small helpers for JSON files (atomic writes)."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import stat
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import platform_support


# Windows: a virus scanner or the search indexer can hold the target for a moment;
# os.replace then fails with PermissionError. Retry a few times before giving up.
REPLACE_RETRIES = 5
REPLACE_RETRY_SECONDS = 0.05
# Name of a damaged file set aside: schedules.20261221-231500.json (a second one: ...-2.json)
SET_ASIDE_NAME = re.compile(r"(?P<stem>[\w-]+)\.(?P<stamp>\d{8}-\d{6})(-\d+)?(?P<suffix>\.\w+)")


def replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
    """os.replace; on Windows retried up to 5 times (50 ms apart) on PermissionError."""
    if not platform_support.IS_WINDOWS:
        os.replace(src, dst)
        return
    for attempt in range(REPLACE_RETRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == REPLACE_RETRIES - 1:
                raise
            time.sleep(REPLACE_RETRY_SECONDS)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def file_time(path: Path) -> str:
    """When the file was written, in the same form as `now_iso`."""
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


MAX_DEPTH = 100  # deeper content can be read, but a copy or an answer of it ends in a RecursionError
PART_DEPTH = 80  # of what a model or another program wrote: the file it is kept in has levels of its own around it
_HALF_CHARACTER = re.compile(rb"\\u[dD][89a-fA-F]")


def _finite(text: str) -> float | None:
    value = float(text)
    return value if math.isfinite(value) else None


_DECODER = json.JSONDecoder(parse_float=_finite, parse_constant=lambda _: None,
                            parse_int=lambda text: int(text) if len(text) <= 20 else None)


def too_deep(data: Any, most: int = MAX_DEPTH) -> bool:
    """Is it nested `most` levels or deeper? A tuple counts: a file holds it as a list."""
    level = [[data]]
    for _ in range(most):
        level = [value for item in level for value in (item.values() if isinstance(item, dict) else item)
                 if isinstance(value, (dict, list, tuple))]
        if not level:
            return False
    return True


def parse_json(raw: bytes) -> Any:
    """Content of a data file, which may come from somebody else's backup. ValueError: it is damaged.

    What Python reads but no answer can send and no file can hold again does not stay: half a character becomes
    "\ufffd", a number without end becomes null.
    """
    try:
        data = _DECODER.decode(raw.decode("utf-8"))
    except RecursionError:
        raise ValueError("Nested too deep") from None
    if too_deep(data):
        raise ValueError("Nested too deep")
    if _HALF_CHARACTER.search(raw):  # also in front of every whole one that is written this way
        text = json.dumps(data, ensure_ascii=False)
        data = json.loads(text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace"))
    return data


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return parse_json(path.read_bytes())
    except (ValueError, OSError):  # damaged, or not there
        return default


def readable_part(raw: bytes) -> Any:
    """What stands before the damage in a file that `write_json` wrote, with one value per line; None if there is nothing.

    An entry the damage cuts through is left out whole: half of it could mean something else.
    """
    text = raw.decode("utf-8", "replace")
    try:
        _DECODER.decode(text)
    except json.JSONDecodeError as exc:
        lines = text[:exc.pos].split("\n")[:-1]
    except RecursionError:
        return None
    else:
        lines = [text]
    begun: list[tuple[int, str]] = []
    for number, line in enumerate(lines):
        line = line.strip()
        if line.endswith(("{", "[")):
            begun.append((number, line))
        elif begun and line.rstrip(",") in ("}", "]"):
            begun.pop()
    cut = next((depth for depth, (_, line) in enumerate(begun) if depth > 1 or depth and line in ("{", "[")), None)
    if cut is not None:
        lines, begun = lines[:begun[cut][0]], begun[:cut]
    rest = "".join("}" if line.endswith("{") else "]" for _, line in reversed(begun))
    try:
        return parse_json(("\n".join(lines).rstrip().rstrip(",") + rest).encode("utf-8"))
    except ValueError:
        return None


def fitting(value: Any, shape: Any) -> Any:
    """`value` without the parts that are of another kind than `shape` says; None if it is itself.

    A shape is a type (or several), `{name: shape}` for an object, where unknown names stay as they are, or `[shape]`
    for a list, where entries of another kind are left out. One wrong field then costs that field and nothing else.
    """
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            return None
        kept = {}
        for key, item in value.items():
            if key in shape and item is not None and (item := fitting(item, shape[key])) is None:
                continue
            kept[key] = item
        return kept
    if isinstance(shape, list):
        return [item for item in (fitting(item, shape[0]) for item in value) if item is not None] if isinstance(value, list) else None
    if isinstance(value, bool) and shape is not bool:
        return None  # for Python it is a number
    return value if isinstance(value, shape) else None


def filled(data: dict[str, Any], needed: dict[str, Any]) -> dict[str, Any]:
    """`data` with what every reader relies on, where it is missing or null."""
    return {**needed, **{key: value for key, value in data.items() if value is not None or key not in needed}}


_named: set[Path] = set()


def name_damaged(log: logging.Logger, path: Path) -> None:
    """A file that is left out stands in the log once and not with every list."""
    if path not in _named:
        _named.add(path)
        log.warning("%s is damaged and left out", path.name)


def write_json(path: Path, data: Any, mode: int | None = None) -> None:
    """ValueError for what `parse_json` would not read again: the file that is there stays."""
    if too_deep(data):
        raise ValueError("Nested too deep")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            # Without fsync a power loss can leave an empty file behind.
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_private_text(path: Path, text: str) -> None:
    """Write text atomically, readable only by the owner (0600)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_or_set_aside(path: Path, valid: Callable[[Any], bool], broken_dir: Path) -> tuple[Any, Path | None]:
    """Read a JSON file that holds something a person made: `(data, None)`.

    A damaged file goes to `broken_dir` instead of being replaced by the next save, and what can still be read of it
    takes its place: `(that or None, the copy)`. `(None, None)`: there is no file. A file that cannot be read at
    the moment (OSError) is not damaged; the error goes to the caller.
    """
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None, None
    try:
        data = parse_json(raw)
    except ValueError:
        data = None
    if valid(data):
        return data, None
    part, aside = _save_what_is_left(path, raw, lambda part: valid(part) and _holds(part), broken_dir)
    if part is None:
        path.unlink()
    return part, aside


def mend(path: Path, valid: Callable[[Any], bool], broken_dir: Path, add: Callable[[Any], Any] = lambda part: part) -> Any:
    """The same for a file that is one thing of many (a storyboard, the note of a picture): what stands in it now, or None.

    One that is no JSON is copied to `broken_dir`. What can be read of it takes its place, completed by `add`; if that is
    nothing, the file stays. One that is readable and still no use (from another version, say) stays without a copy.
    """
    raw = path.read_bytes()
    try:
        data = parse_json(raw)
    except ValueError:
        return _save_what_is_left(path, raw, valid, broken_dir, add, stays=True)[0]
    return data if valid(data) else None


def _holds(part: Any) -> bool:
    """Is there an entry in one of its lists, or a value if it has none? An empty list is no better than a new file."""
    lists = [value for value in (part.values() if isinstance(part, dict) else part) if isinstance(value, (dict, list))]
    return any(lists) if lists else bool(part)


def _save_what_is_left(path: Path, raw: bytes, valid: Callable[[Any], bool], broken_dir: Path,
                       add: Callable[[Any], Any] = lambda part: part, stays: bool = False) -> tuple[Any, Path]:
    """`stays`: a file nothing can be read of is looked at again and again, so its copy is made only once."""
    part = add(readable_part(raw))
    if not valid(part):
        return None, keep_copy(path, broken_dir, raw if stays else None)
    aside = keep_copy(path, broken_dir)
    write_json(path, part, stat.S_IMODE(path.stat().st_mode))
    remember(broken_dir, [aside.name], RESCUED)
    return part, aside


def aside_name(path: Path, broken_dir: Path) -> Path:
    broken_dir.mkdir(parents=True, exist_ok=True)
    return unique_target(broken_dir, f"{path.stem}.{datetime.now():%Y%m%d-%H%M%S}{path.suffix}")


def keep_copy(path: Path, broken_dir: Path, raw: bytes | None = None) -> Path:
    """A copy in the folder of the damaged files. With `raw`, what `path` holds: one of the same damage is enough."""
    if raw is not None and broken_dir.is_dir():
        for there in broken_dir.glob("*.????????-??????*"):
            name = SET_ASIDE_NAME.fullmatch(there.name)
            if name and name["stem"] == path.stem and there.stat().st_size == len(raw) and there.read_bytes() == raw \
                    and not written_since(path, there):
                return there
    aside = aside_name(path, broken_dir)
    copy_whole(path, aside)
    return aside


def copy_whole(path: Path, target: Path) -> None:
    """A copy with the time of `path`. It gets its name only when it is complete: a full disk leaves none that looks whole."""
    fd, tmp = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as copy, path.open("rb") as source:
            shutil.copyfileobj(source, copy)
            copy.flush()
            os.fsync(copy.fileno())
        shutil.copystat(path, tmp)
        replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def written_since(path: Path, copy: Path) -> bool:
    """Is `path` newer than its copy, which was made with its time? Then it is damaged anew, even if both are empty:
    the person has to hear about it again."""
    return path.stat().st_mtime - copy.stat().st_mtime > 0.01  # some systems store the time of a copy less exactly


SET_ASIDE_DAYS = 14
# In the folder of the damaged files: what became of each. Its readable part is back in use, or the person knows about it
NOTICES = "notices.json"
RESCUED, SEEN = "rescued", "seen"
_noticing = threading.Lock()


def notices(broken_dir: Path) -> dict[str, str]:
    """Name of a copy -> RESCUED or SEEN."""
    return fitting(read_json(broken_dir / NOTICES), {}) or {}


def remember(broken_dir: Path, names: list[str], state: str) -> None:
    with _noticing:
        kept = {name: old for name, old in notices(broken_dir).items() if (broken_dir / name).exists()}
        write_json(broken_dir / NOTICES, {**kept, **dict.fromkeys(names, state)}, mode=0o600)


def aside_since(stamp: str) -> datetime | None:
    """When the copy with this stamp was made, if that is less than two weeks ago."""
    try:
        since = datetime.strptime(stamp, "%Y%m%d-%H%M%S").astimezone()
    except ValueError:
        return None
    return since if datetime.now(timezone.utc) - since < timedelta(days=SET_ASIDE_DAYS) else None


def set_aside_view(broken_dir: Path, label: str) -> list[dict[str, Any]]:
    """Damaged files of the last two weeks the person has not heard about, for the notice in the app.

    Read from the folder, so the notice is still there after a restart. `label` is the name of
    the folder as shown to the person.
    """
    found = []
    known = notices(broken_dir)
    for path in sorted(broken_dir.glob("*.????????-??????*")) if broken_dir.is_dir() else []:
        name = SET_ASIDE_NAME.fullmatch(path.name)
        if name is None or known.get(path.name) == SEEN or not path.is_file():
            continue
        if since := aside_since(name["stamp"]):
            found.append({"file": name["stem"] + name["suffix"], "copy": f"{label}/{path.name}",
                          "since": since.isoformat(timespec="seconds"), "rescued": known.get(path.name) == RESCUED})
    return found


def unique_target(directory: Path, name: str) -> Path:
    """Find a free file name in `directory` (for the Trash)."""
    target = directory / name
    if not target.exists():
        return target
    stem, suffix = os.path.splitext(name)
    i = 2
    while True:
        candidate = directory / f"{stem}-{i}{suffix}"
        if not candidate.exists():
            return candidate
        i += 1
