"""Small helpers for JSON files (atomic writes)."""

from __future__ import annotations

import json
import os
import re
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


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (ValueError, RecursionError, OSError):  # not UTF-8, no JSON, nested without end, not there
        return default


def write_json(path: Path, data: Any, mode: int | None = None) -> None:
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
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        data = None
    if valid(data):
        return data, None
    broken_dir.mkdir(parents=True, exist_ok=True)
    aside = unique_target(broken_dir, f"{path.stem}.{datetime.now():%Y%m%d-%H%M%S}{path.suffix}")
    replace(path, aside)
    return None, aside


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
