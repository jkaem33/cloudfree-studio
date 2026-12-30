"""Small helpers for JSON files (atomic writes)."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import tempfile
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

    A damaged file moves to `broken_dir` instead of being replaced by the next save:
    `(None, its new place)`. `(None, None)`: there is no file. A file that cannot be read at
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
    aside = _aside_name(path, broken_dir)
    replace(path, aside)
    return None, aside


def _aside_name(path: Path, broken_dir: Path) -> Path:
    broken_dir.mkdir(parents=True, exist_ok=True)
    return unique_target(broken_dir, f"{path.stem}.{datetime.now():%Y%m%d-%H%M%S}{path.suffix}")


def keep_copy(path: Path, broken_dir: Path) -> Path:
    """A copy next to the files `load_or_set_aside` moves away: the file stays in use, but not all of its content."""
    aside = _aside_name(path, broken_dir)
    shutil.copy(path, aside)
    return aside


SET_ASIDE_DAYS = 14


def set_aside_view(broken_dir: Path, label: str) -> list[dict[str, Any]]:
    """Files `load_or_set_aside` moved away in the last two weeks, for the notice in the app.

    Read from the folder, so the notice is still there after a restart. `label` is the name of
    the folder as shown to the person.
    """
    found = []
    for path in sorted(broken_dir.glob("*.????????-??????*")) if broken_dir.is_dir() else []:
        name = SET_ASIDE_NAME.fullmatch(path.name)
        if name is None or not path.is_file():
            continue
        try:
            since = datetime.strptime(name["stamp"], "%Y%m%d-%H%M%S").astimezone()
        except ValueError:
            continue
        if datetime.now(timezone.utc) - since < timedelta(days=SET_ASIDE_DAYS):
            found.append({"file": name["stem"] + name["suffix"], "copy": f"{label}/{path.name}",
                          "since": since.isoformat(timespec="seconds")})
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
