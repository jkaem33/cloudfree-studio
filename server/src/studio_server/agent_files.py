"""The one folder an agent may touch (folder_agent.py): list, search, read and write text files. Word, Excel, PowerPoint
and PDF files are only read: `documents.py` makes a text of them, and nothing could write one back.

Every path the model names goes through `Folder.path`. It stays below the folder the person chose, follows no link,
and refuses hidden files, Studio's own data and program, and files that look like secrets. What may be chosen at
all is decided by the same check as for shared knowledge folders (`knowledge.Folders.check`), again before every write.

Texts have "\\n" as the line end in here. `TextFile.encode` puts back what the file had: its encoding, its byte
order mark and its line ends, line by line if they are mixed.
"""

from __future__ import annotations

import codecs
import contextlib
import errno
import hashlib
import os
import re
import secrets
import stat as stat_mod
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Callable, Iterator, Mapping

from . import i18n, platform_support, text_encoding
from .config import SERVER_DIR
from .documents import CHAT_TEXT_EXTENSIONS, MAX_UPLOAD_BYTES, OFFICE_EXTENSIONS, TEXT_EXTENSIONS
from .folder_drives import is_backup
from .knowledge import SKIP_DIRS, Folders, _fold, _hidden, _win_hidden, _within
from .storage import replace
from .text_edits import LineDiff

FILE_MAX_BYTES = 2_000_000
LIST_MAX = 250
SEARCH_HITS = 50
SEARCH_FILES = 5000
SEARCH_SECONDS = 10.0
SURVEY_FILES = 20_000
SURVEY_SECONDS = 5.0
SURVEY_NAMES = 50
LINE_MAX = 200
READ_LINE_MAX = 2000

_DOCUMENTS = {".pdf", *OFFICE_EXTENSIONS}
# Names of files with keys and passwords. They are listed as skipped, and never read, changed or moved.
_SECRET = re.compile(
    r"\.env.*|.*\.(env|pem|key|p12|pfx|p8|jks|keystore|kdbx?|ppk|gpg|asc|ovpn|mobileprovision|keychain(-db)?|agekey)"
    r"|id_(rsa|dsa|ecdsa|ed25519)(\..*)?|service[-_]?account.*\.json|wallet\.dat|htpasswd|netrc|authorized_keys|known_hosts"
    # not a page or program about passwords (password.tsx)
    r"|(.*[-_. ])?(credentials?|secrets?|passwords?|passwd|passw(o|oe|ö)rter|passwort|kennw(o|oe|ö)rter)"
    r"(\.(txt|md|json|ya?ml|ini|cfg|conf|toml|csv|xml|properties|" + "|".join(sorted(end[1:] for end in _DOCUMENTS)) + "))?",
    re.IGNORECASE)
_SECRET_TEXT = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----")
# Read by nothing here: saves opening them while searching
_BINARY = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".tif", ".tiff", ".bmp", ".ico", ".icns", ".doc", ".xls", ".ppt",
           ".odt", ".ods", ".odp", ".pages", ".numbers", ".epub", ".msg", ".zip", ".gz", ".tgz", ".7z", ".rar", ".dmg", ".iso", ".mp3",
           ".m4a", ".wav", ".flac", ".mp4", ".mov", ".mkv", ".avi", ".webm", ".exe", ".dll", ".so", ".dylib", ".o", ".a", ".class",
           ".jar", ".pyc", ".whl", ".woff", ".woff2", ".ttf", ".otf", ".sqlite", ".db", ".gguf", ".safetensors", ".bin", ".psd"} - _DOCUMENTS
_TEXTS = {*TEXT_EXTENSIONS, *CHAT_TEXT_EXTENSIONS}
# Windows cannot open a file relative to a folder that is already open
_BY_FOLDER = os.open in os.supports_dir_fd
_FOLDER = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
_NO_LINK = getattr(os, "O_NOFOLLOW", 0)
_BYTES = getattr(os, "O_BINARY", 0)
_UMASK = os.umask(0)
os.umask(_UMASK)
_WINDOWS_NAMES = re.compile(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?", re.IGNORECASE)

i18n.register({
    "agent.file.outside": {
        "en": "This is outside the folder: {path}", "de": "Das liegt außerhalb des Ordners: {path}"},
    "agent.file.folder_gone": {
        "en": "The folder “{path}” is not there any more, or it may not be used any more.",
        "de": "Den Ordner „{path}“ gibt es nicht mehr, oder er darf nicht mehr benutzt werden."},
    "agent.file.drive_gone": {
        "en": "The drive “{path}” with this folder is not connected.", "de": "Die Platte „{path}“ mit diesem Ordner ist nicht angeschlossen."},
    "agent.file.foreign": {
        "en": "{path} belongs to a system or to somebody else.", "de": "{path} gehört zu einem System oder zu jemand anderem."},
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
    "agent.file.folder_name": {
        "en": "{path}: only files can be renamed or moved here, not folders.",
        "de": "{path}: Umbenennen und Verschieben geht hier nur bei Dateien, nicht bei Ordnern."},
    "agent.file.name": {"en": "This file name is not possible: {path}", "de": "Dieser Dateiname geht nicht: {path}"},
    "agent.file.too_big": {
        "en": "{path} is too large (over {mb} MB).", "de": "{path} ist zu groß (über {mb} MB)."},
    "agent.file.binary": {"en": "{path} is not a text file.", "de": "{path} ist keine Textdatei."},
    "agent.file.read_only": {
        "en": "{path} can only be read here, not changed. Put the result into a new text file (.md or .txt), or describe the change in the report.",
        "de": "{path} kann der Agent nur lesen, nicht ändern."},
    "agent.file.only_text": {
        "en": "{path}: only text files can be written here, for example with the ending .md, .txt or .csv.",
        "de": "{path}: Der Agent schreibt nur Textdateien, zum Beispiel mit der Endung .md, .txt oder .csv."},
    "agent.file.scan": {
        "en": "{path} is a scan: it has pictures of pages and no text.",
        "de": "{path} ist eingescannt: Darin sind nur Bilder der Seiten und kein Text."},
    "agent.file.locked": {"en": "{path} is locked with a password.", "de": "{path} ist mit einem Passwort geschützt."},
    "agent.file.no_words": {"en": "There is no text in {path}.", "de": "In {path} steht kein Text."},
    "agent.file.broken": {
        "en": "{path} could not be read. It seems to be damaged.", "de": "{path} ließ sich nicht lesen. Die Datei ist wohl beschädigt."},
    "agent.file.not_yet": {"en": "{path} is not read yet.", "de": "{path} ist noch nicht gelesen."},
    "agent.file.cloud": {
        "en": "{path} is only in the cloud and not on this computer.", "de": "{path} liegt nur in der Cloud und nicht auf diesem Computer."},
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
    return bool(_SECRET.fullmatch(unicodedata.normalize("NFC", name)))  # a Mac can keep an umlaut in two parts


def secret_text(text: str) -> bool:
    return bool(_SECRET_TEXT.search(text))


def is_document(name: str) -> bool:
    """A Word, Excel, PowerPoint or PDF file, as far as `documents.py` has a reader for it: read, never written."""
    return Path(name).suffix.lower() in _DOCUMENTS


def writable(name: str) -> bool:
    """A text in a file called .docx or .png would be a broken file."""
    return not is_document(name) and Path(name).suffix.lower() not in _BINARY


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
            return text_encoding.encode(body, self.encoding)
        except UnicodeEncodeError as exc:
            raise Refused("agent.file.encoding", path=path, encoding=self.encoding, char=body[exc.start]) from None


NEW_FILE = TextFile("", "")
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
    new = text.split("\n")
    ends = [usual] * len(new)
    for _, a, a2, b, b2 in LineDiff(_ENDS.split(raw), new).get_opcodes():
        if a2 - a == b2 - b:  # the same lines, or as many others in their place
            kept = found[a:a2]  # the last line has no end
            ends[b:b + len(kept)] = kept
    return "".join(line + end for line, end in zip(new[:-1], ends, strict=False)) + new[-1]


def _found(line: str, words: list[str]) -> str | None:
    """The part of a line that shows one of the words, None: none is in it."""
    folded = _fold(line)
    at = min((n for n in map(folded.find, words) if n >= 0), default=-1)
    if at < 0:
        return None
    line = line.strip()
    if len(line) <= LINE_MAX or at < LINE_MAX - 50:
        return line[:LINE_MAX]
    start = min(at - LINE_MAX // 3, len(line) - LINE_MAX)
    return "…" + line[start:start + LINE_MAX]


def decode(data: bytes, path: str) -> TextFile:
    try:
        raw, encoding = text_encoding.decode(data)
    except ValueError:
        raise Refused("agent.file.binary", path=path) from None
    if encoding == text_encoding.GUESSED and ("\ufffd" in raw or data.startswith(codecs.BOM_UTF8)):
        raise Refused("agent.file.binary", path=path)  # written back it would not be the same file
    if re.search(r"[\x00-\x08\x0e-\x1a\x1c-\x1f]", raw):
        raise Refused("agent.file.binary", path=path)
    if secret_text(raw):
        raise Refused("agent.file.secret", path=path)
    return TextFile(_ENDS.sub("\n", raw), digest(data), encoding, raw)


class Folder:
    """`root` was checked by `folders.check` (the rules of the shared folders). `folders` knows the drive it was chosen on."""

    def __init__(self, root: Path, folders: Folders) -> None:
        self.chosen = str(root)
        self.root = folders.current(root)
        self.folders = folders
        self.excluded = [*map(_resolved, folders.excluded), *own_program()]

    def still_there(self) -> None:
        """The folder is still the one that was chosen: not replaced by a link, still on its drive and one that may be used."""
        if self.folders.allowed({"pfad": self.chosen}) != self.root or self._own(self.root):
            raise self._gone()

    def _gone(self) -> Refused:
        drive = self.folders.unplugged(self.chosen)
        return Refused("agent.file.drive_gone", path=drive) if drive else Refused("agent.file.folder_gone", path=self.root.name)

    def _own(self, path: Path) -> bool:
        return is_backup(path) or any(_within(path, other) for other in self.excluded)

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
            if self.folders.is_foreign(at):
                raise Refused("agent.file.foreign", path=rel)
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

    def target(self, raw: Any, source: str | None) -> str:
        """The new path of `source`. A disk that ignores upper and lower case finds "readme.md" under "README.md":
        that is the same file, and it gets the new spelling. A folder does not."""
        rel, path = self.path(raw, new=True)
        if rel and rel == source:
            *above, name = (unicodedata.normalize("NFC", part) for part in self.clean(raw))
            if name != unicodedata.normalize("NFC", path.name):
                return "/".join([*rel.split("/")[:-1], self.clean(raw)[-1]])
            there = unicodedata.normalize("NFC", rel).split("/")[:-1]
            if above[len(above) - len(there):] != there:  # the name of the chosen folder may stand before it
                raise Refused("agent.file.folder_name", path="/".join(there))
        return rel

    def taken(self, rel: str, by: str | None = None) -> bool:
        """Is something at `rel`? Not `by` itself, which such a disk also finds under its new spelling."""
        path = self.root / rel
        if by is not None and rel != by and _fold(rel) == _fold(by):
            return path.name in os.listdir(path.parent)
        return os.path.lexists(path)

    # ---- Opening ----------------------------------------------------------------------------
    # `path` looks at names. Somebody else who may write in the folder could put a link in place of a folder right after
    # that. So everything is opened from the chosen folder down, part by part, and a link on the way is an error.
    @contextlib.contextmanager
    def _inside(self, rel: str, create: bool = False) -> Iterator[int | None]:
        """The open folder `rel`. None on Windows: there it only has to lie where its path says."""
        parts = rel.split("/") if rel else []
        if not _BY_FOLDER:
            folder = self.root / rel
            for _ in range(2):  # before a new folder is made, and after it
                if _fold(os.path.realpath(folder)) != _fold(folder):
                    raise Refused("agent.file.link", path=rel or self.root.name)
                if create:
                    folder.mkdir(parents=True, exist_ok=True)
            yield None
            return
        at = self._open_root()
        try:
            for n, part in enumerate(parts, 1):
                try:
                    try:
                        below = os.open(part, _FOLDER | _NO_LINK, dir_fd=at)
                    except FileNotFoundError:
                        if not create:
                            raise
                        with contextlib.suppress(FileExistsError):
                            os.mkdir(part, dir_fd=at)
                        below = os.open(part, _FOLDER | _NO_LINK, dir_fd=at)
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise Refused("agent.file.link", path="/".join(parts[:n])) from None
                    raise
                above, at = at, below
                os.close(above)
            yield at
        finally:
            os.close(at)

    def _open_root(self) -> int:
        """The chosen folder. A link in its place, or in place of a folder above it, leads somewhere else."""
        try:
            if whole := getattr(os, "O_NOFOLLOW_ANY", 0):  # macOS looks at the whole path
                return os.open(self.root, _FOLDER | whole)
            through = getattr(os, "O_PATH", 0)  # a folder above may let us pass and still not be readable
            at = os.open(self.root.anchor, _FOLDER | through)
            parts = self.root.parts[1:]
            for n, part in enumerate(parts, 1):
                try:
                    below = os.open(part, _FOLDER | _NO_LINK | (through if n < len(parts) else 0), dir_fd=at)
                finally:
                    os.close(at)
                at = below
            return at
        except OSError:
            raise self._gone() from None

    @contextlib.contextmanager
    def open(self, rel: str) -> Iterator[BinaryIO]:
        """The file `rel`, spelled as `path` or `walk` gave it."""
        above, _, name = rel.rpartition("/")
        with self._inside(above) as folder:
            file = self.root / rel if folder is None else name
            kind = os.stat(file, dir_fd=folder, follow_symlinks=False).st_mode
            if not stat_mod.S_ISREG(kind):
                raise Refused("agent.file.link" if stat_mod.S_ISLNK(kind) else "agent.file.not_a_file", path=rel)
            fd = os.open(file, os.O_RDONLY | _BYTES | _NO_LINK | getattr(os, "O_NONBLOCK", 0), dir_fd=folder)
        try:
            if not stat_mod.S_ISREG(os.fstat(fd).st_mode):
                raise Refused("agent.file.not_a_file", path=rel)
            if folder is None:
                self._really_there(rel, fd)
        except BaseException:
            os.close(fd)
            raise
        with os.fdopen(fd, "rb") as f:
            yield f

    def _really_there(self, rel: str, fd: int) -> None:
        """Windows: is this open file the one that lies at `rel`, without any link on the way?"""
        real = os.path.realpath(self.root / rel)
        if _fold(real) == _fold(self.root / rel):
            with open(real, "rb") as there:
                if os.path.sameopenfile(fd, there.fileno()):
                    return
        raise Refused("agent.file.link", path=rel)

    # ---- Reading ----------------------------------------------------------------------------
    def load(self, raw: Any) -> tuple[str, TextFile]:
        rel, _ = self.path(raw)
        return rel, self.read(rel)

    def read(self, rel: str) -> TextFile:
        """A text file, with everything it takes to write it back."""
        if is_document(rel):
            raise Refused("agent.file.read_only", path=rel)
        return decode(self.contents(rel, FILE_MAX_BYTES), rel)

    def contents(self, rel: str, most: int) -> bytes:
        if secret_name(rel.rsplit("/", 1)[-1]):
            raise Refused("agent.file.secret", path=rel)
        try:
            if platform_support.only_online((self.root / rel).lstat()):  # before it is opened: that could fetch it
                raise Refused("agent.file.cloud", path=rel)
            with self.open(rel) as f:
                data = f.read(most + 1)
        except OSError as exc:
            raise Refused("agent.file.denied", path=rel, reason=exc.strerror or type(exc).__name__) from None
        if len(data) > most:
            raise Refused("agent.file.too_big", path=rel, mb=round(most / 2**20))
        return data

    def use(self, rel: str, size: int) -> str:
        """What the agent can do with a file, before anything of it is read: "change", "read", or why neither is possible."""
        suffix = Path(rel).suffix.lower()
        if suffix in _BINARY:
            return "agent.file.binary"
        if size > (MAX_UPLOAD_BYTES if suffix in _DOCUMENTS else FILE_MAX_BYTES):
            return "agent.file.too_big"
        try:
            if platform_support.only_online((self.root / rel).lstat()):
                return "agent.file.cloud"
            if suffix in _DOCUMENTS or suffix in _TEXTS:
                return "read" if suffix in _DOCUMENTS else "change"
            with self.open(rel) as f:
                start = f.read(1024)
        except (OSError, Refused):
            return "agent.file.denied"
        return "agent.file.binary" if b"\0" in start and not start.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "change"

    def survey(self, note: Any = None) -> dict[str, Any]:
        """How many files the agent can change, only read, or not read at all. `names`: the first ones of the last kind.
        `more`: there are too many files to look at each."""
        found: dict[str, Any] = {"change": 0, "read": 0, "none": 0, "names": [], "more": False}
        seen, until = 0, time.monotonic() + SURVEY_SECONDS
        for name, _path, is_dir, size in self.walk(note=note):
            if is_dir:
                continue
            if seen >= SURVEY_FILES or time.monotonic() > until:
                found["more"] = True
                break
            seen += 1
            use = self.use(name, size)
            if use not in found:
                if len(found["names"]) < SURVEY_NAMES:
                    found["names"].append(name)
                    if note:
                        note(name, use)
                use = "none"
            found[use] += 1
        return found

    def _entries(self, rel: str) -> list[tuple[str, bool, bool, int]]:
        """(name, is a link, is a folder, size) of what is in a folder."""
        rows = []
        with self._inside(rel) as folder, os.scandir(self.root / rel if folder is None else folder) as entries:
            for entry in entries:
                try:
                    link, is_dir = entry.is_symlink(), entry.is_dir(follow_symlinks=False)
                    rows.append((entry.name, link, is_dir, 0 if is_dir or link else entry.stat(follow_symlinks=False).st_size))
                except OSError:
                    continue
        return sorted(rows, key=lambda row: _fold(row[0]))

    def walk(self, start: str = "", depth: int = 99, note: Any = None) -> Iterator[tuple[str, Path, bool, int]]:
        """(path, real path, is a folder, size) below `start`. `note(path, reason key)` hears what is left out."""
        rel, folder = self.path(start)
        if not folder.is_dir():
            raise Refused("agent.file.not_a_folder", path=rel)
        waiting = [(rel, folder, depth)]
        while waiting:
            rel, folder, left = waiting.pop(0)
            try:
                entries = self._entries(rel)
            except (OSError, Refused) as exc:
                if note:
                    note(rel or ".", exc.key if isinstance(exc, Refused) else "agent.file.denied")
                continue
            for own_name, link, is_dir, size in entries:
                name = f"{rel}/{own_name}" if rel else own_name
                path = folder / own_name
                why = None
                if _hidden(own_name) or _win_hidden(path):
                    why = "agent.file.hidden"
                elif link:
                    why = "agent.file.link"
                elif is_dir and own_name in SKIP_DIRS:
                    why = "agent.file.skipped_dir"
                elif self._own(path):
                    why = "agent.file.studio"
                elif is_dir and self.folders.is_foreign(path):
                    why = "agent.file.foreign"
                elif not is_dir and secret_name(own_name):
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
               note: Any = None, document: Callable[[str], str] | None = None) -> tuple[list[tuple[str, int, str]], int, bool]:
        """Lines with one of the words between "|", ignoring case: (path, line, text), the number of files with hits,
        and whether the search ended early. `overlay`: contents the agent proposed; None: proposed to go, or no text.
        `document` gives the text of a Word, Excel, PowerPoint or PDF file. `note(path, reason key)` hears what was not searched."""
        overlay = dict(overlay or {})
        words = [w for w in (_fold(part.strip()) for part in needle.split("|")) if w and w != "/"]
        hits: list[tuple[str, int, str]] = []
        files, seen, until = set(), 0, time.monotonic() + SEARCH_SECONDS

        def look(rel: str, text: str) -> None:
            for n, line in enumerate(text.split("\n"), 1):
                if (part := _found(line, words)) is not None:
                    files.add(rel)
                    hits.append((rel, n, part))
                    if len(hits) >= SEARCH_HITS:
                        return

        def text_of(rel: str) -> str:
            return document(rel) if document and is_document(rel) else self.read(rel).text

        if not words:
            return [], 0, False
        try:
            rel, there = self.path(start)
        except Refused:
            rel, there = self.path(start, new=True)[0], None
            if not any(name == rel or name.startswith(rel + "/") for name in overlay):
                raise
        rel = start if overlay.get(start) is not None else rel  # a new spelling, under which such a disk finds the old file
        if rel in overlay or there is not None and there.is_file():
            look(rel, overlay.pop(rel) or "" if rel in overlay else text_of(rel))
            return hits, len(files), len(hits) >= SEARCH_HITS
        for name, path, is_dir, size in self.walk(start, note=note) if there is not None else ():
            if len(hits) >= SEARCH_HITS or seen >= SEARCH_FILES or time.monotonic() > until:
                return hits, len(files), True
            if is_dir:
                continue
            seen += 1
            if name in overlay:
                look(name, overlay.pop(name) or "")
                continue
            why, began = self.use(name, size) if path.suffix.lower() not in _TEXTS else None, time.monotonic()
            if why is None or why in ("change", "read"):
                try:
                    look(name, text_of(name))
                    why = None
                except Refused as exc:
                    why = exc.key
                if is_document(name):
                    until += time.monotonic() - began  # `document` has a limit of its own
            if why and note:
                note(name, why)
        for name, text in overlay.items():
            if text and (not rel or name.startswith(rel + "/")) and len(hits) < SEARCH_HITS:
                look(name, text)
        return hits, len(files), len(hits) >= SEARCH_HITS

    # ---- Writing (only agent_states.write_all calls these, after it kept a copy) -------------------
    def write(self, rel: str, data: bytes, like: Path | None = None, gone: int | None = None) -> None:
        """Replace or create a file in one step. A new version keeps what belongs to the old one besides its text.
        `like`: an earlier state comes back, and this file, if it is there, has the rights and tags of that time.
        `gone`: the file that had this name until a moment ago, still open."""
        rel, path = self.path(rel, new=True)
        if secret_name(path.name):
            raise Refused("agent.file.secret", path=rel)
        above = rel.rpartition("/")[0]
        part = path.with_name(f".studio-{secrets.token_hex(8)}.tmp")
        with self._inside(above, create=True) as folder:
            here = part if folder is None else part.name
            fd = os.open(here, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BYTES | _NO_LINK, 0o600, dir_fd=folder)
            try:
                with os.fdopen(fd, "wb") as made, self._apart(folder, part.name, made) as (f, at):
                    fd = f.fileno()
                    if folder is None:
                        self._really_there(f"{above}/{part.name}" if above else part.name, fd)
                    try:
                        if folder is not None:  # before the text: a folder can hand on that others may read
                            self._take_over(path.name, folder, fd, like, gone)
                        f.write(data)
                        f.flush()
                        os.fsync(fd)
                        if folder is not None:
                            os.replace(part.name, path.name, src_dir_fd=at, dst_dir_fd=folder)
                    except BaseException:
                        if folder is not None:
                            with contextlib.suppress(OSError):  # the list can also forbid to delete it
                                platform_support.close_to_others(fd)
                        raise
                if folder is None:
                    if path.exists():
                        platform_support.replace_text(path, part)
                    else:
                        replace(part, path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(here, dir_fd=folder)
                raise

    @staticmethod
    @contextlib.contextmanager
    def _apart(folder: int | None, name: str, made: BinaryIO) -> Iterator[tuple[BinaryIO, int | None]]:
        """(the new file for a text, the open folder it is in). That is `made`, unless others could have opened it by now:
        then a second one, in a folder that nobody else can enter, with the list that `made` has from its folder."""
        if folder is None or not platform_support.open_from_birth(made.fileno()):
            yield made, folder
            return
        room = f".studio-{secrets.token_hex(8)}"
        os.mkdir(room, 0o700, dir_fd=folder)
        try:
            at = os.open(room, _FOLDER | _NO_LINK, dir_fd=folder)
            try:
                platform_support.close_to_others(at)  # an error if somebody put another folder in its place
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NO_LINK, 0o600, dir_fd=at)
                try:
                    with os.fdopen(fd, "wb") as f:
                        platform_support.take_list(made.fileno(), fd)
                        platform_support.close_to_others(made.fileno())  # the list can also forbid to delete it
                        os.unlink(name, dir_fd=folder)
                        yield f, at
                finally:
                    with contextlib.suppress(OSError):  # else it has its place by now
                        os.unlink(name, dir_fd=at)
            finally:
                os.close(at)
        finally:
            with contextlib.suppress(OSError):
                os.rmdir(room, dir_fd=folder)

    @staticmethod
    def _take_over(name: str, folder: int, new: int, like: Path | None, gone: int | None) -> None:
        """Until now `new` is a private file. It stays one if nobody knows any more who could read the earlier state."""
        flags, opened = os.O_RDONLY | _NO_LINK | os.O_NONBLOCK, []
        try:
            kept = old = None
            if like is not None:
                with contextlib.suppress(OSError):
                    opened.append(kept := os.open(like, flags))
            with contextlib.suppress(FileNotFoundError):
                opened.append(old := os.open(name, flags, dir_fd=folder))
            if old is None:
                old = gone
            if kept is not None:
                platform_support.keep_traits(kept, new, back=True, now=old)
            elif like is not None:
                platform_support.close_to_others(new)
            elif old is not None:
                platform_support.keep_traits(old, new)
            else:
                os.fchmod(new, 0o666 & ~_UMASK)
        finally:
            for fd in opened:
                os.close(fd)

    def narrow(self, rel: str, like: Path | int) -> None:
        """A file that was only moved back: nobody may read it who could not read the earlier one (`like`, as in `write`,
        or an open file)."""
        with contextlib.suppress(OSError), open(like, "rb", closefd=not isinstance(like, int)) as kept, self.open(rel) as f:
            before, after = os.fstat(kept.fileno()), os.fstat(f.fileno())
            then, now = stat_mod.S_IMODE(before.st_mode), stat_mod.S_IMODE(after.st_mode)
            if before.st_gid != after.st_gid:
                then = platform_support.without_group(kept.fileno()) & platform_support.without_group(f.fileno())
            if not platform_support.same_list(kept.fileno(), f.fileno()):
                platform_support.close_to_others(f.fileno())
            elif now & ~then & 0o077:
                os.fchmod(f.fileno(), now & (then | 0o700))

    def rename(self, source: str, target: str) -> None:
        """Another name or another place in the folder. Nothing is overwritten."""
        source = self.path(source)[0]
        target = self.target(target, source)
        if self.taken(target, source):
            raise Refused("agent.file.exists", path=target)
        (above, _, name), (new_above, _, new_name) = source.rpartition("/"), target.rpartition("/")
        with self._inside(above) as folder, self._inside(new_above, create=True) as new_folder:
            if folder is None:
                platform_support.rename(self.root / source, self.root / target)
            else:
                os.rename(name, new_name, src_dir_fd=folder, dst_dir_fd=new_folder)

    def trash(self, rel: str) -> None:
        rel, path = self.path(rel)
        with self._inside(rel.rpartition("/")[0]):
            platform_support.move_to_trash(path)

    def sha(self, rel: str) -> str | None:
        """The digest of what is there now, None: nothing. Whatever it is, also what `read` refuses."""
        rel, path = self.path(rel, new=True)
        if not os.path.lexists(path):
            return None
        try:
            with self.open(rel) as f:
                return hashlib.file_digest(f, "sha256").hexdigest()
        except OSError as exc:
            raise Refused("agent.file.denied", path=rel, reason=exc.strerror or type(exc).__name__) from None


def _resolved(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def own_program() -> list[Path]:
    """Studio's own code. An agent that could change it could change its own rights."""
    root = SERVER_DIR.parent
    return [_resolved(root if (root / "setup.sh").is_file() else SERVER_DIR)]
