"""Downloading and installing catalog entries: resumable HTTPS, sha256, archives, Trash.

Used by the in-app model manager (`models.py`, in a worker thread) and by `setup.sh`
(`model_setup.py`). Everything here is synchronous and knows nothing about the server.

Rules:

- Only URLs from the catalog, only to its hosts. Redirects are followed by hand and
  only to the catalog's `redirect_hosts` (the CDNs of Hugging Face and GitHub), always
  over HTTPS. No cookies, no credentials, no `.netrc`; a proxy only from
  `HTTPS_PROXY`/`https_proxy`.
- Each file is written to `<target>.part`. An interrupted download resumes with an
  HTTP Range request. The finished file must have the catalog's size and sha256, then
  it is renamed to its final name in one step. A mismatch is never installed.
- Archives (llama.cpp) are verified first and then unpacked into a temporary folder
  next to the target; members with absolute paths, `..` or links outside are refused.
- Deleting moves to the Trash (`move_to_trash`, see platform_support: the system Trash on
  macOS/Linux, the Recycle Bin on Windows), never removes model files directly.
  Only own temporary files (`.part`, unpacked leftovers, the verified archive after
  unpacking) are removed.
"""

from __future__ import annotations

import errno
import hashlib
import logging
import os
import shutil
import stat
import tarfile
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

import httpx

from . import platform_support
from .catalog import Catalog, CatalogFile, Entry
from .integrity import sha256_file, Stopped

log = logging.getLogger("studio.models")

CHUNK = 1024 * 1024
MAX_REDIRECTS = 8
RETRIES = 5
RETRY_DELAYS = (2.0, 5.0, 10.0, 20.0, 30.0)
# HTTP answers worth another try (rate limit, timeouts, server trouble); 403/404 are final
RETRY_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})
# Longest Retry-After we honor (seconds); a longer one waits this long and tries anyway
MAX_RETRY_AFTER = 120.0
# Extra free space kept on the drive (and an estimate for unpacked archives)
DISK_MARGIN_BYTES = 512 * 1024 * 1024
UNPACK_FACTOR = 3
USER_AGENT = "CloudfreeStudio-model-manager/1"
TIMEOUT = httpx.Timeout(connect=20.0, read=60.0, write=60.0, pool=20.0)


class DownloadError(Exception):
    """A download or install step failed. `code` is stable for the UI and tests."""

    def __init__(self, code: str, message: str = "", **info: Any) -> None:
        super().__init__(message or code)
        self.code = code
        self.info = info


class Interrupted(Exception):
    """Pause, cancel or shutdown. `reason` says which."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ---- remote endpoints (for the network self-test) ---------------------------------
class ActiveRemotes:
    """IP addresses of the download connections that are open right now.

    The network self-test (netwatch.py) treats sockets to these addresses as the
    download the person started, not as unexpected traffic.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hosts: dict[str, int] = {}

    def add(self, host: str) -> None:
        with self._lock:
            self._hosts[host] = self._hosts.get(host, 0) + 1

    def remove(self, host: str) -> None:
        with self._lock:
            n = self._hosts.get(host, 0) - 1
            if n > 0:
                self._hosts[host] = n
            else:
                self._hosts.pop(host, None)

    def hosts(self) -> set[str]:
        with self._lock:
            return set(self._hosts)

    def __bool__(self) -> bool:
        with self._lock:
            return bool(self._hosts)


REMOTES = ActiveRemotes()


class Peers:
    """The addresses of one transfer among the active remotes, until its client has closed.

    `trace` (an httpx request extension) reports each connection as soon as it stands. Waiting for
    the answer would leave a gap in which the self-test takes the connection for unexpected traffic.
    """

    def __init__(self, remotes: ActiveRemotes) -> None:
        self.remotes = remotes
        self.known: list[str] = []

    def add(self, host: str | None) -> None:
        if host and host not in self.known:
            self.known.append(host)
            self.remotes.add(host)

    def trace(self, event: str, info: dict[str, Any]) -> None:
        if event == "connection.connect_tcp.complete":
            self.add(_stream_host(info.get("return_value")))

    def __enter__(self) -> Peers:
        return self

    def __exit__(self, *_exc: object) -> None:
        for host in self.known:
            self.remotes.remove(host)


def _peer_host(response: httpx.Response) -> str | None:
    return _stream_host(response.extensions.get("network_stream"))


def _stream_host(stream: Any) -> str | None:
    if stream is None:
        return None
    try:
        addr = stream.get_extra_info("server_addr")
    except Exception:  # noqa: BLE001 - only informative
        return None
    if isinstance(addr, tuple) and addr:
        return str(addr[0])
    return None


# ---- helpers ---------------------------------------------------------------------
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def drive_problem(exc: OSError) -> str | None:
    """Error code when the drive refused, not the network: waiting and trying again does not help."""
    if exc.errno in platform_support.DISK_FULL:
        return "disk_full"
    if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return "not_writable"
    return "drive_error" if exc.errno in (errno.EIO, errno.ENXIO, errno.ENODEV) else None


def disk_free(path: Path) -> int | None:
    return platform_support.disk_free(path)


def make_client(proxy: str | None = None) -> httpx.Client:
    """A client without environment magic: no .netrc, no cookies kept, no redirects."""
    proxy = proxy or os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None
    return httpx.Client(
        timeout=TIMEOUT,
        follow_redirects=False,
        trust_env=False,
        proxy=proxy,
        headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
    )


@dataclass
class Progress:
    """Progress of one entry (all its files)."""

    total: int
    done: int = 0
    file: str | None = None
    phase: str = "download"  # "check" | "download" | "verify" | "unpack"


@dataclass
class Control:
    """Pause/cancel from another thread. `reason()` is None while it may continue."""

    _reason: str | None = None
    _event: threading.Event = field(default_factory=threading.Event)

    def stop(self, reason: str) -> None:
        if self._reason is None:
            self._reason = reason
        self._event.set()

    def reason(self) -> str | None:
        return self._reason

    def check(self) -> None:
        if self._reason is not None:
            raise Interrupted(self._reason)

    def wait(self, seconds: float) -> None:
        if self._event.wait(seconds):
            self.check()


# ---- one file --------------------------------------------------------------------
class _RetryableStatus(Exception):
    """The server answered with a status that may work on another try (see RETRY_STATUS)."""

    def __init__(self, status: int, retry_after: float | None) -> None:
        super().__init__(f"HTTP {status}")
        self.status = status
        self.retry_after = retry_after


def _retry_after(value: str | None) -> float | None:
    """Retry-After in seconds (only the delta-seconds form; a date counts as unknown)."""
    if not value:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    return min(max(seconds, 0.0), MAX_RETRY_AFTER)


class Fetcher:
    """Resumable download of one URL into `<target>.part`, hashed on the way.

    Network trouble and retryable HTTP answers (RETRY_STATUS) are tried again, up to
    len(retry_delays) times in a row; the count starts over whenever bytes arrived since the
    last failure, so a long download on a shaky line keeps going as long as it makes progress.
    """

    def __init__(
        self,
        cat: Catalog,
        *,
        client_factory: Callable[[], httpx.Client] = make_client,
        control: Control | None = None,
        remotes: ActiveRemotes = REMOTES,
        retry_delays: tuple[float, ...] = RETRY_DELAYS,
    ) -> None:
        self.cat = cat
        self.client_factory = client_factory
        self.control = control or Control()
        self.remotes = remotes
        self.retry_delays = retry_delays

    def _open(self, client: httpx.Client, url: str, offset: int, peers: Peers) -> httpx.Response:
        """GET with Range, following only allowed redirects.

        The peer of every hop goes into `peers` and into the active remotes right away: the
        connection of a redirect stays open in the client's pool until the client closes, and
        the network self-test must count it as part of this download (the caller removes them).
        """
        if not self.cat.url_allowed(url):
            raise DownloadError("host_not_allowed", url=url)
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            headers = {"Range": f"bytes={offset}-"} if offset else {}
            request = client.build_request("GET", current, headers=headers, extensions={"trace": peers.trace})
            response = client.send(request, stream=True)
            peers.add(_peer_host(response))
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                response.close()
                if not location:
                    raise DownloadError("bad_redirect", url=current)
                nxt = urljoin(current, location)
                if not self.cat.url_allowed(nxt, redirect=True):
                    raise DownloadError("redirect_not_allowed", url=_strip_query(nxt))
                current = nxt
                continue
            return response
        raise DownloadError("too_many_redirects", url=url)

    def fetch(self, f: CatalogFile, target: Path, progress: Progress,
              on_progress: Callable[[Progress], None] | None = None) -> str:
        """Download `f` to `target` (via `.part`) and return its sha256. Raises on mismatch."""
        from . import enterprise
        if not enterprise.downloads():
            enterprise.require_online()
        part = target.with_name(target.name + ".part")
        part.parent.mkdir(parents=True, exist_ok=True)
        hasher = hashlib.sha256()
        offset = file_size(part)
        if offset > f.size:
            part.unlink()
            offset = 0
        base_done = progress.done
        if offset:
            # Resume: hash what is already there first
            progress.phase = "check"
            with open(part, "rb") as fh:
                while True:
                    self.control.check()
                    chunk = fh.read(8 * CHUNK)
                    if not chunk:
                        break
                    hasher.update(chunk)
                    progress.done += len(chunk)
                    if on_progress:
                        on_progress(progress)
            offset = progress.done - base_done
        progress.phase = "download"
        attempt = 0
        while offset < f.size:
            self.control.check()
            before = offset
            try:
                offset = self._transfer(f, part, offset, hasher, progress, base_done, on_progress)
            except Interrupted:
                raise
            except DownloadError as exc:
                if exc.code != "restart":
                    raise
                # The server ignored the Range request: start this file over
                hasher = hashlib.sha256()
                progress.done = base_done
                offset = 0
                continue
            except platform_support.TransferRefused as exc:
                if exc.reason == "checksum":
                    part.unlink(missing_ok=True)
                    raise DownloadError("checksum", file=f.path) from exc
                if exc.reason == "http":
                    raise DownloadError("http", status=exc.status, file=f.path) from exc
                raise DownloadError(exc.reason, host=urlsplit(f.url).hostname or "") from exc
            except (httpx.HTTPError, OSError, _RetryableStatus) as exc:
                problem = drive_problem(exc) if isinstance(exc, OSError) else None
                # On Windows, a virus scanner can hold the file for a moment: then try again like after a network error
                held = platform_support.IS_WINDOWS and isinstance(exc, OSError) and exc.errno == errno.EACCES
                if problem and not held:
                    raise DownloadError(problem) from exc
                if not isinstance(exc, _RetryableStatus):
                    # Continue from what actually reached the disk (a status answer wrote nothing)
                    hasher, offset = _rehash(part, self.control)
                    progress.done = base_done + offset
                if offset > before:
                    attempt = 0  # progress since the last failure: a fresh set of tries
                attempt += 1
                if attempt > len(self.retry_delays):
                    if isinstance(exc, _RetryableStatus):
                        raise DownloadError("http", status=exc.status, file=f.path) from exc
                    raise DownloadError(problem or "network", str(exc)) from exc
                delay = self.retry_delays[attempt - 1]
                if isinstance(exc, _RetryableStatus) and exc.retry_after is not None:
                    delay = max(delay, exc.retry_after)
                log.warning("Download of %s interrupted (%s); retrying in %.0f s", f.path, exc, delay)
                self.control.wait(delay)
        digest = hasher.hexdigest()
        if file_size(part) != f.size or digest != f.sha256:
            try:
                part.unlink()
            except OSError:
                pass
            raise DownloadError("checksum", file=f.path)
        return digest

    def _transfer(self, f: CatalogFile, part: Path, offset: int, hasher: Any, progress: Progress,
                  base_done: int, on_progress: Callable[[Progress], None] | None) -> int:
        from . import enterprise
        if enterprise.enabled():
            if not any(e.id in enterprise.downloads() and f in e.files for e in self.cat.entries):
                raise DownloadError("network")
            # The service continues at a whole block; the bytes up to `offset` that come twice are dropped here.
            start = offset - offset % platform_support.BROKER_BLOCK
            drop = offset - start
            try:
                with part.open("ab") as stream:
                    for chunk in platform_support.broker_chunks(f.sha256, start, f.size, self.control.check):
                        data = chunk[drop:]
                        drop -= min(drop, len(chunk))
                        if data:
                            stream.write(data)
                            hasher.update(data)
                            progress.done += len(data)
                            if on_progress:
                                on_progress(progress)
                    stream.flush()
                    os.fsync(stream.fileno())
            except platform_support.TransferRefused as exc:
                if exc.reason == "http" and exc.status in RETRY_STATUS:
                    raise _RetryableStatus(exc.status, None) from exc
                raise
            return f.size
        # The peers go last: the pooled connections of the redirects close with the client
        with Peers(self.remotes) as peers, self.client_factory() as client:
            response = self._open(client, f.url, offset, peers)
            try:
                return self._receive(response, f, part, offset, hasher, progress, base_done, on_progress)
            finally:
                response.close()

    def _receive(self, response: httpx.Response, f: CatalogFile, part: Path, offset: int, hasher: Any,
                 progress: Progress, base_done: int, on_progress: Callable[[Progress], None] | None) -> int:
        status = response.status_code
        if status == 416 and offset:
            # Range not satisfiable: the part is complete or bigger than the file
            if offset == f.size:
                return offset
            part.unlink()
            raise DownloadError("restart")
        if status == 200 and offset:
            response.close()
            part.unlink()
            raise DownloadError("restart")
        if status == 206:
            start = _content_range_start(response.headers.get("content-range"))
            if start != offset:
                part.unlink()
                raise DownloadError("restart")
        elif status in RETRY_STATUS:
            raise _RetryableStatus(status, _retry_after(response.headers.get("retry-after")))
        elif status != 200:
            raise DownloadError("http", status=status, file=f.path)
        mode = "ab" if offset else "wb"
        with open(part, mode) as fh:
            for chunk in response.iter_raw():  # as received: pause/cancel react quickly
                self.control.check()
                if offset + len(chunk) > f.size:
                    raise DownloadError("too_large", file=f.path)
                fh.write(chunk)
                hasher.update(chunk)
                offset += len(chunk)
                progress.done = base_done + offset
                if on_progress:
                    on_progress(progress)
            fh.flush()
            os.fsync(fh.fileno())
        if offset < f.size:
            raise httpx.ReadError("connection closed early")
        return offset


def _strip_query(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def _content_range_start(value: str | None) -> int | None:
    # "bytes 100-199/200"
    if not value or not value.startswith("bytes "):
        return None
    try:
        return int(value[6:].split("-", 1)[0])
    except ValueError:
        return None


def _rehash(part: Path, control: Control) -> tuple[Any, int]:
    h = hashlib.sha256()
    n = 0
    try:
        with open(part, "rb") as fh:
            while True:
                control.check()
                chunk = fh.read(8 * CHUNK)
                if not chunk:
                    break
                h.update(chunk)
                n += len(chunk)
    except FileNotFoundError:
        pass
    return h, n


# ---- archives -------------------------------------------------------------------------
def _safe_member(name: str) -> bool:
    if not name or name.startswith(("/", "\\")) or "\\" in name or ":" in name.split("/", 1)[0]:
        return False
    return ".." not in Path(name).parts


def unpack(archive: Path, kind: str, dest: Path) -> None:
    """Unpack a verified archive into `dest` (exists, empty). Refuses unsafe members."""
    try:
        _unpack(archive, kind, dest)
    except (tarfile.TarError, zipfile.BadZipFile) as exc:
        # includes tarfile's "data" filter refusing links out of dest or special files
        raise DownloadError("unsafe_archive", member=str(exc)[:200]) from exc


def _unpack(archive: Path, kind: str, dest: Path) -> None:
    if kind == "tar.gz":
        with tarfile.open(archive, "r:gz") as tar:
            for m in tar.getmembers():
                if not _safe_member(m.name):
                    raise DownloadError("unsafe_archive", member=m.name)
            # "data" filter: no absolute paths, no links out of dest, no device files
            tar.extractall(dest, filter="data")
    elif kind == "zip":
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                if not _safe_member(info.filename):
                    raise DownloadError("unsafe_archive", member=info.filename)
            zf.extractall(dest)
            for info in zf.infolist():
                mode = (info.external_attr >> 16) & 0o777
                if mode & 0o111 and not info.is_dir():
                    try:
                        os.chmod(dest / info.filename, mode | stat.S_IRUSR)
                    except OSError:
                        pass
    else:
        raise DownloadError("unsafe_archive", member=kind)


def set_current(root: Path, name: str) -> None:
    """`<root>/current` -> `name`: a symlink, or a text file where symlinks fail (Windows)."""
    link = root / "current"
    tmp = root / f".current.{os.getpid()}"
    try:
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        os.symlink(name, tmp, target_is_directory=True)
        os.replace(tmp, link)
    except OSError:
        if link.is_symlink():
            link.unlink()
        link.write_text(name + "\n", encoding="utf-8")


# Program that proves an unpacked engine build is complete, per engine kind
ENGINE_BINARIES: dict[str, tuple[str, ...]] = {"llamacpp": ("llama-server",), "sdcpp": ("sd-cli", "sd")}
# All builds (cpu, vulkan, cuda) of one release share the folder <engine>/<program>/<build>.
# The installed one is named in this file inside it; without the file (installs before 2.0)
# any variant counts as installed, as before.
VARIANT_MARKER = ".variant"


def installed_variant(folder: Path) -> str | None:
    """The engine variant written at unpack time, None if unknown."""
    try:
        text = (folder / VARIANT_MARKER).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text or None


def current_llama_build(root: Path) -> str | None:
    """The build `<engine>/llama.cpp/current` points to, if that folder has llama-server."""
    return current_build(root, "llama-server")


def current_build(root: Path, binary_name: str | tuple[str, ...]) -> str | None:
    """The build `<root>/current` points to (symlink or text file), if that folder has the program."""
    names = (binary_name,) if isinstance(binary_name, str) else tuple(binary_name)
    current = root / "current"
    name = None
    try:
        if current.is_symlink():
            name = os.readlink(current)
        elif current.is_file():
            name = current.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return None
    return name if any(find_binary(root / name, n) for n in names) else None


def find_binary(folder: Path, name: str) -> Path | None:
    """`name` at the top of `folder`, in bin/ or build/bin/, or the same one sub folder down
    (`<sub>/<name>`, `<sub>/bin/<name>`, `<sub>/build/bin/<name>`): release archives differ."""
    names = [name, name + ".exe"]
    rels = [rel for n in names for rel in (n, f"bin/{n}", f"build/bin/{n}")]
    for rel in rels:
        p = folder / rel
        if p.is_file():
            return p
    try:
        children = [c for c in sorted(folder.iterdir()) if c.is_dir()]
    except OSError:
        return None
    for child in children:
        for rel in rels:
            p = child / rel
            if p.is_file():
                return p
    return None


# ---- Trash ----------------------------------------------------------------------------
def trash_dir_for(path: Path) -> Path | None:
    """The Trash folder for `path`: STUDIO_TRASH_DIR, else the system's (per volume on macOS).

    None on Windows without STUDIO_TRASH_DIR: the system Recycle Bin (platform_support).
    """
    return platform_support.trash_dir_for(Path(path))


def move_to_trash(path: Path) -> Path | None:
    """Move a file or folder to the Trash (restorable). Never deletes.

    Returns the new path, or None when it went to the Windows Recycle Bin.
    """
    try:
        return platform_support.move_to_trash(Path(path))
    except FileExistsError as exc:  # no free name in the Trash (as before 2.0)
        raise DownloadError("trash_failed", path=Path(path).name) from exc


# ---- installing an entry ------------------------------------------------------------
@dataclass
class Dirs:
    models_dir: Path
    engine_root: Path
    engine_models_dir: Path | None = None

    def install_dir(self, e: Entry) -> Path:
        return e.install_dir(self.models_dir, self.engine_root, self.engine_models_dir)

    def target(self, e: Entry, f: CatalogFile) -> Path:
        return e.download_target(f, self.models_dir, self.engine_root, self.engine_models_dir)


def file_state(e: Entry, f: CatalogFile, dirs: Dirs) -> dict[str, Any]:
    """{"state": missing|partial|complete, "present_bytes"} for one file (stat only)."""
    if f.unpack:
        done = archive_installed(e, dirs)
        part = file_size(dirs.target(e, f).with_name(f.path + ".part"))
        if done:
            return {"state": "complete", "present_bytes": f.size}
        return {"state": "partial" if part else "missing", "present_bytes": min(part, f.size)}
    target = dirs.target(e, f)
    size = file_size(target)
    if size == f.size:
        return {"state": "complete", "present_bytes": f.size}
    part = file_size(target.with_name(target.name + ".part"))
    present = max(size, part)
    if present:
        return {"state": "partial", "present_bytes": min(present, f.size)}
    return {"state": "missing", "present_bytes": 0}


def archive_installed(e: Entry, dirs: Dirs) -> bool:
    folder = dirs.install_dir(e)
    kind = (e.engine or {}).get("kind")
    if kind in ENGINE_BINARIES:
        if not any(find_binary(folder, name) is not None for name in ENGINE_BINARIES[kind]):
            return False
        wanted = (e.engine or {}).get("variant")
        have = installed_variant(folder)
        # Another build of the same release in the folder: this entry is not installed
        return wanted is None or have is None or have == wanted
    try:
        return folder.is_dir() and any(folder.iterdir())
    except OSError:
        return False


def install_state(e: Entry, dirs: Dirs) -> tuple[str, list[dict[str, Any]]]:
    files = [{"path": f.path, "size": f.size, **file_state(e, f, dirs)} for f in e.files]
    states = {f["state"] for f in files}
    if states == {"complete"}:
        return "complete", files
    if states == {"missing"}:
        return "missing", files
    return "partial", files


def remaining_bytes(e: Entry, dirs: Dirs) -> int:
    """Bytes still to download."""
    return sum(f.size - file_state(e, f, dirs)["present_bytes"] for f in e.files)


def missing_bytes(e: Entry, dirs: Dirs) -> int:
    """Bytes still to download, plus room for unpacking archives: the space it needs on the disk."""
    total = 0
    for f in e.files:
        st = file_state(e, f, dirs)
        if st["state"] != "complete":
            total += f.size - st["present_bytes"]
            if f.unpack:
                total += f.size * UNPACK_FACTOR
    return total


class Installer:
    """Installs one entry: downloads what is missing, verifies, unpacks, links.

    `verified(entry, file, path) -> bool` says whether an existing complete file is already
    known to match the catalog (no need to hash it again). `on_verified(path, sha256)` is
    called for every file proven to match.
    """

    def __init__(
        self,
        cat: Catalog,
        dirs: Dirs,
        *,
        control: Control | None = None,
        client_factory: Callable[[], httpx.Client] = make_client,
        verified: Callable[[Entry, CatalogFile, Path], bool] | None = None,
        on_verified: Callable[[Path, str], None] | None = None,
        on_progress: Callable[[Progress], None] | None = None,
        retry_delays: tuple[float, ...] = RETRY_DELAYS,
        engine_link: str | None = None,
    ) -> None:
        self.cat = cat
        self.dirs = dirs
        self.control = control or Control()
        self.fetcher = Fetcher(cat, client_factory=client_factory, control=self.control, retry_delays=retry_delays)
        self.verified = verified or (lambda *_: False)
        self.on_verified = on_verified or (lambda *_: None)
        self.on_progress = on_progress
        # Name of the Draw Things engine link ("aktuell" legacy, "current" new layout)
        self.engine_link = engine_link

    def _report(self, progress: Progress) -> None:
        if self.on_progress:
            self.on_progress(progress)

    def _reuse_component(self, entry: Entry, part: CatalogFile, target: Path, progress: Progress) -> bool:
        """Reuse matching auxiliary files across variants without sharing writable paths."""
        control = entry.role == "control"
        profile = entry.raw.get("workspace_profile")
        if (not control and (not profile or part == entry.files[0]) or target.exists() or target.is_symlink()
                or target.with_name(target.name + ".part").exists()):
            return False
        for other in self.cat.entries:
            if (other.id == entry.id or other.role != entry.role or part not in other.files
                    or not control and other.raw.get("workspace_profile") != profile):
                continue
            source = self.dirs.target(other, part)
            if (source.is_symlink() or source.parent.is_symlink() or file_size(source) != part.size
                    or not self.verified(other, part, source)):
                continue
            start = progress.done
            target.parent.mkdir(exist_ok=True, parents=True)
            progress.phase = "verify"
            try:
                with tempfile.TemporaryDirectory(dir=target.parent) as temp:
                    copy = Path(temp) / "component"
                    digest = hashlib.sha256()
                    with source.open("rb") as src, copy.open("xb") as dst:
                        while block := src.read(1024 * 1024):
                            self.control.check()
                            if dst.tell() + len(block) > part.size:
                                break
                            dst.write(block)
                            digest.update(block)
                            progress.done = start + dst.tell()
                            self._report(progress)
                    self.control.check()
                    if file_size(copy) == part.size and digest.hexdigest() == part.sha256:
                        os.replace(copy, target)
                        return True
            except OSError:
                log.info("Could not reuse %s, continuing with download", part.path)
            finally:
                progress.phase = "download"
            progress.done = start
        return False

    def install(self, e: Entry) -> list[str]:
        """Run the whole install. Returns the files that were downloaded."""
        progress = Progress(total=e.size)
        downloaded: list[str] = []
        archives: list[tuple[CatalogFile, Path]] = []
        if e.is_archive and archive_installed(e, self.dirs):
            progress.done = progress.total
            self._report(progress)
            return downloaded
        for f in e.files:
            self.control.check()
            target = self.dirs.target(e, f)
            progress.file = f.path
            if file_size(target) == f.size:
                if self.verified(e, f, target):
                    progress.done += f.size
                    self._report(progress)
                else:
                    progress.phase = "verify"
                    start = progress.done

                    def add(n: int, _p: Progress = progress) -> None:
                        _p.done += n
                        self._report(_p)

                    try:
                        digest = sha256_file(target, stop=_StopProxy(self.control), on_bytes=add)
                    except Stopped:
                        self.control.check()
                        raise
                    if digest != f.sha256:
                        # A complete file with the wrong content: never trust it, set it aside.
                        # The space check before the job counted it as present; the Trash keeps
                        # it on the same drive, so check again for the whole file first.
                        free = disk_free(target.parent)
                        if free is not None and f.size + DISK_MARGIN_BYTES > free:
                            raise DownloadError("disk_full")
                        moved = move_to_trash(target)
                        log.warning("Wrong checksum, moved to the Trash: %s -> %s", target, moved)
                        progress.done = start
                        digest = self.fetcher.fetch(f, target, progress, self._report)
                        os.replace(target.with_name(target.name + ".part"), target)
                        downloaded.append(f.path)
                    self.on_verified(target, digest)
            elif self._reuse_component(e, f, target, progress):
                self.on_verified(target, f.sha256)
            else:
                digest = self.fetcher.fetch(f, target, progress, self._report)
                os.replace(target.with_name(target.name + ".part"), target)
                downloaded.append(f.path)
                self.on_verified(target, digest)
            if f.executable:
                mode = target.stat().st_mode
                os.chmod(target, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            if f.unpack:
                archives.append((f, target))
        if archives:
            progress.phase = "unpack"
            self._report(progress)
            self._unpack(e, archives)
        self._link(e)
        progress.done = progress.total
        self._report(progress)
        return downloaded

    def _unpack(self, e: Entry, archives: list[tuple[CatalogFile, Path]]) -> None:
        final = self.dirs.install_dir(e)
        final.parent.mkdir(parents=True, exist_ok=True)
        tmp = final.parent / f".{final.name}.unpack-{os.getpid()}"
        if tmp.exists():
            shutil.rmtree(tmp)  # own leftover from an interrupted unpack
        tmp.mkdir()
        try:
            for f, path in archives:
                unpack(path, f.unpack or "", tmp)
            variant = (e.engine or {}).get("variant")
            if variant and (e.engine or {}).get("kind") in ENGINE_BINARIES:
                (tmp / VARIANT_MARKER).write_text(str(variant) + "\n", encoding="utf-8")
            if final.exists() or final.is_symlink():
                # e.g. the CPU build replaced by the CUDA build: the old one goes to the Trash
                move_to_trash(final)
            platform_support.rename(tmp, final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        from . import enterprise
        if enterprise.managed():
            return  # Keep the pinned source for verification before every managed launch.
        for _, path in archives:
            try:
                path.unlink()  # verified and unpacked: the archive is no longer needed
            except OSError:
                pass

    def _link(self, e: Entry) -> None:
        eng = e.engine or {}
        if eng.get("kind") in ENGINE_BINARIES:
            # llama.cpp: <engine>/llama.cpp/current; stable-diffusion.cpp: <engine>/sd.cpp/current.
            # Only set when there is no valid pointer yet (never override a chosen build).
            build = eng.get("build")
            root = self.dirs.install_dir(e).parent
            if build and current_build(root, ENGINE_BINARIES[eng["kind"]]) is None:
                set_current(root, build)
        elif eng.get("kind") == "drawthings" and self.engine_link:
            root = self.dirs.engine_root
            existing = [root / n for n in ("current", "aktuell") if (root / n).is_symlink() or (root / n).exists()]
            # Never override a version chosen with scripts/verify-engine.sh; only fix a missing link
            if not any(p.exists() for p in existing):
                for p in existing:
                    p.unlink()
                os.symlink(eng.get("version") or e.path, root / self.engine_link, target_is_directory=True)


class _StopProxy:
    """threading.Event-like view of a Control for integrity.sha256_file."""

    def __init__(self, control: Control) -> None:
        self.control = control

    def is_set(self) -> bool:
        return self.control.reason() is not None

    def wait(self, timeout: float) -> bool:
        time.sleep(timeout)
        return self.is_set()


def remove_parts(e: Entry, dirs: Dirs) -> list[Path]:
    """Remove the own `.part` files of an entry (after cancel). Returns what was removed."""
    removed = []
    for f in e.files:
        part = dirs.target(e, f)
        part = part.with_name(part.name + ".part")
        if part.is_file():
            part.unlink()
            removed.append(part)
    return removed


def verify_entry(e: Entry, dirs: Dirs, control: Control | None = None,
                 on_progress: Callable[[Progress], None] | None = None,
                 on_verified: Callable[[Path, str], None] | None = None) -> list[dict[str, Any]]:
    """sha256 of every present file. Returns [{path, state: ok|mismatch|missing}]."""
    control = control or Control()
    progress = Progress(total=e.size, phase="verify")
    out = []
    for f in e.files:
        control.check()
        progress.file = f.path
        if f.unpack:
            ok = archive_installed(e, dirs)
            out.append({"path": f.path, "state": "ok" if ok else "missing"})
            progress.done += f.size
            continue
        target = dirs.target(e, f)
        if file_size(target) != f.size:
            out.append({"path": f.path, "state": "missing" if not target.exists() else "mismatch"})
            progress.done += f.size
            continue

        def add(n: int) -> None:
            progress.done += n
            if on_progress:
                on_progress(progress)

        try:
            digest = sha256_file(target, stop=_StopProxy(control), on_bytes=add)
        except Stopped:
            control.check()
            raise
        if digest == f.sha256:
            out.append({"path": f.path, "state": "ok"})
            if on_verified:
                on_verified(target, digest)
        else:
            out.append({"path": f.path, "state": "mismatch"})
    return out
