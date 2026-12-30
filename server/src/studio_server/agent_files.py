"""The one folder an agent may touch (folder_agent.py): list, search, read and write text files.

Every path the model names goes through `Folder.path`. It stays below the folder the person chose, follows no link,
and refuses hidden files, Studio's own data and program, and files that look like secrets. What may be chosen at
all is decided by the same check as for shared knowledge folders (`knowledge.Folders.check`), again before every write.

Texts have "\\n" as the line end in here. `TextFile.encode` puts back what the file had: its encoding, its byte
order mark and its line ends, line by line if they are mixed.
"""

from __future__ import annotations

import codecs
import difflib
import hashlib
import os
import re
import shutil
import stat as stat_mod
import tempfile
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Mapping

from . import i18n, platform_support
from .config import SERVER_DIR
from .knowledge import SF_DATALESS, SKIP_DIRS, Folders, WissenError, _fold, _hidden, _win_hidden, _within
from .storage import replace

FILE_MAX_BYTES = 2_000_000
LIST_MAX = 250
SEARCH_HITS = 50
SEARCH_FILES = 5000
SEARCH_SECONDS = 10.0
LINE_MAX = 200
READ_LINE_MAX = 2000

# Names of files with keys and passwords. They are listed as skipped, and never read, changed or moved.
_SECRET = re.compile(
    r"\.env.*|.*\.(env|pem|key|p12|pfx|p8|jks|keystore|kdbx?|ppk|gpg|asc|ovpn|mobileprovision|keychain(-db)?|agekey)"
    r"|id_(rsa|dsa|ecdsa|ed25519)(\..*)?|service[-_]?account.*\.json|wallet\.dat|htpasswd|netrc|authorized_keys|known_hosts"
    # not a page or program about passwords (password.tsx)
    r"|(.*[-_. ])?(credentials?|secrets?|passwords?|passwd|passw(o|oe|ö)rter|passwort|kennw(o|oe|ö)rter)"
    r"(\.(txt|md|json|ya?ml|ini|cfg|conf|toml|csv|xml|properties|rtf))?",
    re.IGNORECASE)
_SECRET_TEXT = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----")
# Read by no text tool: saves opening them while searching
_BINARY = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".tif", ".tiff", ".bmp", ".ico", ".icns", ".pdf", ".docx", ".xlsx",
           ".pptx", ".odt", ".ods", ".odp", ".pages", ".numbers", ".zip", ".gz", ".tgz", ".7z", ".rar", ".dmg", ".iso", ".mp3",
           ".m4a", ".wav", ".flac", ".mp4", ".mov", ".mkv", ".avi", ".webm", ".exe", ".dll", ".so", ".dylib", ".o", ".a", ".class",
           ".jar", ".pyc", ".whl", ".woff", ".woff2", ".ttf", ".otf", ".sqlite", ".db", ".gguf", ".safetensors", ".bin", ".psd"}
_UMASK = os.umask(0)
os.umask(_UMASK)
_WINDOWS_NAMES = re.compile(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?", re.IGNORECASE)

i18n.register({
    "agent.file.outside": {
        "en": "This is outside the folder: {path}", "de": "Das liegt außerhalb des Ordners: {path}"},
    "agent.file.folder_gone": {
        "en": "The folder “{path}” is not there any more, or it may not be used any more.",
        "de": "Den Ordner „{path}“ gibt es nicht mehr, oder er darf nicht mehr benutzt werden."},
    "agent.file.missing": {"en": "There is no {path}.", "de": "{path} gibt es nicht."},
    "agent.file.exists": {"en": "{path} already exists.", "de": "{path} gibt es schon."},
    "agent.file.hidden": {
        "en": "{path}: hidden files and folders stay closed.", "de": "{path}: Versteckte Dateien und Ordner bleiben zu."},
    "agent.file.skipped_dir": {
        "en": "{path}: folders with installed packages stay closed.",
        "de": "{path}: Ordner mit installierten Paketen bleiben zu."},
    "agent.file.link": {
        "en": "{path} is a link. The agent does not follow links.", "de": "{path} ist eine Verknüpfung. Der Agent folgt ihnen nicht."},
    "agent.file.studio": {
        "en": "{path} belongs to Cloudfree Studio itself.", "de": "{path} gehört zu Cloudfree Studio selbst."},
    "agent.file.secret": {
        "en": "{path} looks like a file with keys or passwords. It is not read.",
        "de": "{path} sieht nach einer Datei mit Schlüsseln oder Passwörtern aus. Sie wird nicht gelesen."},
    "agent.file.not_a_file": {"en": "{path} is not a file.", "de": "{path} ist keine Datei."},
    "agent.file.not_a_folder": {"en": "{path} is not a folder.", "de": "{path} ist kein Ordner."},
    "agent.file.name": {"en": "This file name is not possible: {path}", "de": "Dieser Dateiname geht nicht: {path}"},
    "agent.file.too_big": {
        "en": "{path} is too large (over {mb} MB).", "de": "{path} ist zu groß (über {mb} MB)."},
    "agent.file.binary": {"en": "{path} is not a text file.", "de": "{path} ist keine Textdatei."},
    "agent.file.cloud": {
        "en": "{path} is only in iCloud and not on this computer.", "de": "{path} liegt nur in iCloud und nicht auf diesem Computer."},
    "agent.file.encoding": {
        "en": "{path} is stored as {encoding}, which has no “{char}”. Use other characters.",
        "de": "{path} ist als {encoding} gespeichert, darin gibt es kein „{char}“. Nimm andere Zeichen."},
    "agent.file.denied": {
        "en": "Reading or writing {path} did not work: {reason}", "de": "{path} ließ sich nicht lesen oder schreiben: {reason}"},
})


class Refused(Exception):
    """Not possible or not allowed. `str()` is for the model (English), `text()` for the person."""

    def __init__(self, key: str, **values: Any) -> None:
        super().__init__(i18n.msg(key, "en", **values))
        self.key, self.values = key, values

    def text(self) -> str:
        return i18n.msg(self.key, **self.values)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def secret_name(name: str) -> bool:
    return bool(_SECRET.fullmatch(name))


def printable(name: str) -> str:
    """A name on Linux can be any bytes. What is no UTF-8 in it cannot be shown, saved or sent to the page."""
    return os.fsencode(name).decode("utf-8", "replace")


@dataclass(frozen=True)
class TextFile:
    """A text file as it is on the disk now. `text` has "\\n" as the line end and no byte order mark."""

    text: str
    sha: str
    encoding: str = "utf-8"
    raw: str = ""  # with its own line ends

    def encode(self, text: str, path: str = "") -> bytes:
        body = text if text == self.text and "\r" not in self.raw else with_line_ends(self.raw, text)
        try:
            return _BOMS.get(self.encoding, b"") + body.encode(_CODEC.get(self.encoding, self.encoding))
        except UnicodeEncodeError as exc:
            raise Refused("agent.file.encoding", path=path, encoding=self.encoding, char=body[exc.start]) from None


NEW_FILE = TextFile("", "")
_BOMS = {"utf-8-sig": codecs.BOM_UTF8, "utf-16-le": codecs.BOM_UTF16_LE, "utf-16-be": codecs.BOM_UTF16_BE}
_CODEC = {"utf-8-sig": "utf-8"}
_ENDS = re.compile(r"\r\n|\r|\n")


def with_line_ends(raw: str, text: str) -> str:
    """`text` ("\\n") with the line ends of `raw`. If they are mixed, every line keeps its own."""
    found = _ENDS.findall(raw)
    kinds = set(found)
    if not kinds or kinds == {"\n"}:
        return text
    usual = max(sorted(kinds), key=found.count)
    if len(kinds) == 1:
        return text.replace("\n", usual)
    old, new = _ENDS.split(raw), text.split("\n")
    ends = [usual] * len(new)
    start = 0
    while start < min(len(old), len(new)) and old[start] == new[start]:
        start += 1
    end = 0
    while end < min(len(old), len(new)) - start and old[-1 - end] == new[-1 - end]:
        end += 1
    pairs = [(i, i) for i in range(start)]
    pairs += [(len(old) - 1 - i, len(new) - 1 - i) for i in range(end)]
    for _, a, a2, b, b2 in difflib.SequenceMatcher(None, old[start:len(old) - end], new[start:len(new) - end], False).get_opcodes():
        if a2 - a == b2 - b:  # the same lines, or as many others in their place
            pairs += [(start + a + i, start + b + i) for i in range(a2 - a)]
    for a, b in pairs:
        if a < len(found):
            ends[b] = found[a]
    return "".join(line + end for line, end in zip(new[:-1], ends, strict=False)) + new[-1]


def decode(data: bytes, path: str) -> TextFile:
    encoding = next((name for name, mark in _BOMS.items() if data.startswith(mark)), None)
    body = data[len(_BOMS[encoding]):] if encoding else data
    try:
        raw = body.decode(_CODEC.get(encoding, encoding) if encoding else "utf-8")
        encoding = encoding or "utf-8"
    except UnicodeDecodeError:
        if encoding:
            raise Refused("agent.file.binary", path=path) from None
        try:
            raw, encoding = body.decode("cp1252"), "cp1252"
        except UnicodeDecodeError:
            raise Refused("agent.file.binary", path=path) from None
    if re.search(r"[\x00-\x08\x0e-\x1a\x1c-\x1f]", raw):
        raise Refused("agent.file.binary", path=path)
    if _SECRET_TEXT.search(raw):
        raise Refused("agent.file.secret", path=path)
    return TextFile(_ENDS.sub("\n", raw), digest(data), encoding, raw)


class Folder:
    """`root` was checked by `folders.check` (the rules of the shared folders)."""

    def __init__(self, root: Path, folders: Folders) -> None:
        self.root = root
        self.folders = folders
        self.excluded = [*map(_resolved, folders.excluded), *own_program()]

    def still_there(self) -> None:
        """The folder is still the one that was chosen: not replaced by a link, still one that may be used."""
        try:
            now = self.folders.check(str(self.root))
        except (WissenError, ValueError):
            now = None
        if now != self.root or self._own(self.root):
            raise Refused("agent.file.folder_gone", path=self.root.name)

    def _own(self, path: Path) -> bool:
        return any(_within(path, other) for other in self.excluded)

    # ---- Paths ------------------------------------------------------------------------------
    def clean(self, raw: Any) -> list[str]:
        """The parts of a path as the model wrote it. [] is the folder itself."""
        text = str(raw or "").strip().strip("\"'`").replace("\\", "/")
        inside = str(self.root).replace(os.sep, "/")
        if _fold(text) == _fold(inside) or _fold(text).startswith(_fold(inside) + "/"):
            text = text[len(inside):].lstrip("/")
        if text.startswith(("/", "~")) or re.match(r"[A-Za-z]:", text):
            raise Refused("agent.file.outside", path=text)
        parts = [part for part in text.split("/") if part not in ("", ".")]
        for part in parts:
            if part == "..":
                raise Refused("agent.file.outside", path=text)
            if len(part) > 200 or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) < 0xE000 for c in part) or platform_support.IS_WINDOWS and (
                    re.search(r'[<>:"|?*]', part) or part.endswith((" ", ".")) or _WINDOWS_NAMES.fullmatch(part)):
                raise Refused("agent.file.name", path=text)
        return parts

    def path(self, raw: Any, *, new: bool = False) -> tuple[str, Path]:
        """(path in the folder with "/", the real path). `new`: the last parts need not be there yet."""
        parts = self.clean(raw)
        if len(parts) > 1 and _fold(parts[0]) == _fold(self.root.name) and not (self.root / parts[0]).exists():
            parts = parts[1:]  # models like to start with the name of the folder
        at, done = self.root, []
        there = True
        for part in parts:
            if there:
                part, there = self._on_disk(at, part, new)
            at, done = at / part, [*done, part]
            rel = "/".join(done)
            if _hidden(part) or _win_hidden(at):
                raise Refused("agent.file.hidden", path=rel)
            if part in SKIP_DIRS:
                raise Refused("agent.file.skipped_dir", path=rel)
            if at.is_symlink():
                raise Refused("agent.file.link", path=rel)
            if self._own(at):
                raise Refused("agent.file.studio", path=rel)
        if not there and not new:
            raise Refused("agent.file.missing", path="/".join(done))
        return "/".join(done), at

    @staticmethod
    def _on_disk(folder: Path, part: str, new: bool) -> tuple[str, bool]:
        """The name as the disk spells it, and whether it is there. APFS and NTFS ignore upper and lower case,
        and a name can hold its umlauts in two parts: one file must not get two names in one run."""
        try:
            names = os.listdir(folder)
        except NotADirectoryError:
            raise Refused("agent.file.not_a_folder", path=folder.name) from None
        except OSError as exc:
            raise Refused("agent.file.denied", path=folder.name, reason=exc.strerror) from None
        if part in names:
            return part, True
        same = [name for name in names if unicodedata.normalize("NFC", name) == unicodedata.normalize("NFC", part)]
        there = os.path.lexists(folder / part)
        if not same and (not new or there):
            same = [name for name in names if _fold(name) == _fold(part)]
        if len(same) == 1:
            return same[0], True
        if there:  # the short name of Windows (STUDIO~1): a second name, under which none of the checks would know the file
            raise Refused("agent.file.name", path=part)
        return part, False

    # ---- Reading ----------------------------------------------------------------------------
    def load(self, raw: Any) -> tuple[str, TextFile]:
        rel, path = self.path(raw)
        return rel, self.read(rel, path)

    def read(self, rel: str, path: Path) -> TextFile:
        if secret_name(path.name):
            raise Refused("agent.file.secret", path=rel)
        try:
            st = path.lstat()
            if not stat_mod.S_ISREG(st.st_mode):
                raise Refused("agent.file.not_a_file", path=rel)
            if getattr(st, "st_flags", 0) & SF_DATALESS:
                raise Refused("agent.file.cloud", path=rel)
            if st.st_size > FILE_MAX_BYTES:
                raise Refused("agent.file.too_big", path=rel, mb=FILE_MAX_BYTES // 1_000_000)
            data = path.read_bytes()
        except OSError as exc:
            raise Refused("agent.file.denied", path=rel, reason=exc.strerror or type(exc).__name__) from None
        return decode(data, rel)

    def walk(self, start: str = "", depth: int = 99, note: Any = None) -> Iterator[tuple[str, Path, bool, int]]:
        """(path, real path, is a folder, size) below `start`. `note(path, reason key)` hears what is left out."""
        rel, folder = self.path(start)
        if not folder.is_dir():
            raise Refused("agent.file.not_a_folder", path=rel)
        waiting = [(rel, folder, depth)]
        while waiting:
            rel, folder, left = waiting.pop(0)
            try:
                entries = sorted(os.scandir(folder), key=lambda e: _fold(e.name))
            except OSError:
                if note:
                    note(rel or ".", "agent.file.denied")
                continue
            for entry in entries:
                name = f"{rel}/{entry.name}" if rel else entry.name
                path = folder / entry.name
                try:
                    link, is_dir = entry.is_symlink(), entry.is_dir(follow_symlinks=False)
                    size = 0 if is_dir or link else entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                why = None
                if _hidden(entry.name) or _win_hidden(path):
                    why = "agent.file.hidden"
                elif link:
                    why = "agent.file.link"
                elif is_dir and entry.name in SKIP_DIRS:
                    why = "agent.file.skipped_dir"
                elif self._own(path):
                    why = "agent.file.studio"
                elif not is_dir and secret_name(entry.name):
                    why = "agent.file.secret"
                elif printable(name) != name:
                    why = "agent.file.name"
                if why:
                    if note:
                        note(printable(name), why)
                    continue
                yield name, path, is_dir, size
                if is_dir and left > 1:
                    waiting.append((name, path, left - 1))

    def search(self, needle: str, start: str = "", overlay: Mapping[str, str | None] | None = None,
               note: Any = None) -> tuple[list[tuple[str, int, str]], int, bool]:
        """Lines with one of the words between "|", ignoring case: (path, line, text), the number of files with hits,
        and whether the search ended early. `overlay`: contents the agent proposed; None: proposed to go."""
        overlay = dict(overlay or {})
        words = [w for w in (_fold(part.strip()) for part in needle.split("|")) if w and w != "/"]
        hits: list[tuple[str, int, str]] = []
        files, seen, until = set(), 0, time.monotonic() + SEARCH_SECONDS

        def look(rel: str, text: str) -> None:
            for n, line in enumerate(text.split("\n"), 1):
                folded = _fold(line)
                if any(word in folded for word in words):
                    files.add(rel)
                    hits.append((rel, n, line.strip()[:LINE_MAX]))
                    if len(hits) >= SEARCH_HITS:
                        return

        if not words:
            return [], 0, False
        try:
            rel, single = self.path(start)
        except Refused:
            rel, single = "/".join(self.clean(start)), None
            if rel not in overlay:
                raise
        if single is None or single.is_file():
            look(rel, overlay.pop(rel) or "" if rel in overlay else self.read(rel, single).text)
            return hits, len(files), len(hits) >= SEARCH_HITS
        for name, path, is_dir, size in self.walk(start, note=note):
            if len(hits) >= SEARCH_HITS or seen >= SEARCH_FILES or time.monotonic() > until:
                return hits, len(files), True
            if is_dir:
                continue
            seen += 1
            if name in overlay:
                look(name, overlay.pop(name) or "")
            elif path.suffix.lower() not in _BINARY and size <= FILE_MAX_BYTES:
                try:
                    look(name, self.read(name, path).text)
                except Refused as exc:
                    if note and exc.key == "agent.file.secret":
                        note(name, exc.key)
        for name, text in overlay.items():
            if text and (not rel or name.startswith(rel + "/")) and len(hits) < SEARCH_HITS:
                look(name, text)
        return hits, len(files), len(hits) >= SEARCH_HITS

    # ---- Writing (only agent_states.write_all calls these, after it kept a copy) -------------------
    def write(self, rel: str, data: bytes) -> None:
        """Replace or create a file in one step; the rights of the old one stay."""
        rel, path = self.path(rel, new=True)
        if secret_name(path.name):
            raise Refused("agent.file.secret", path=rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".studio-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if path.exists():
                shutil.copymode(path, tmp)
            elif not platform_support.IS_WINDOWS:
                os.chmod(tmp, 0o666 & ~_UMASK)  # mkstemp makes a private file
            replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def sha(self, rel: str) -> str | None:
        """The digest of what is there now, None: nothing. Whatever it is, also what `read` refuses."""
        rel, path = self.path(rel, new=True)
        if not os.path.lexists(path):
            return None
        if not path.is_file():
            raise Refused("agent.file.not_a_file", path=rel)
        with path.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()


def _resolved(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def own_program() -> list[Path]:
    """Studio's own code. An agent that could change it could change its own rights."""
    root = SERVER_DIR.parent
    return [_resolved(root if (root / "setup.sh").is_file() else SERVER_DIR)]
