"""Managed offline policy. The signed enterprise package also contains a mandatory marker."""

import asyncio
import contextlib
import errno
import functools
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import threading

from . import guard_mac, i18n, platform_support

i18n.register({
    "enterprise.changed": {
        "en": "{name} was changed after the download and is not used. Remove it under Models and load it again, or ask your IT.",
        "de": "{name} wurde nach dem Laden verändert und wird nicht benutzt. "
              "Entferne es unter Modelle und lade es neu, oder frag deine IT.",
    },
    "enterprise.extra_file": {
        "en": "{name} is not used: its folder contains a file that does not belong there ({file}).",
        "de": "{name} wird nicht benutzt: In seinem Ordner liegt eine Datei, die nicht dazugehört ({file}).",
    },
    "enterprise.unlisted": {
        "en": "This model or tool is not approved for the Enterprise mode. Choose an approved one under Models, or ask your IT.",
        "de": "Dieses Modell oder Werkzeug ist im Enterprise-Modus nicht freigegeben. "
              "Wähl unter Modelle ein freigegebenes, oder frag deine IT.",
    },
})

MARKER = Path(__file__).with_name("enterprise.lock")
_session = None
_broker_key = b""
_log = None


_chain = ""
_audit_lock = threading.Lock()
_log_path = None
_last_sample = None
_last_row = 0
_count = 0  # nonlocal sockets found, over all starts the log knows about
_last_violation = None  # time of the last one
stop_code = 0  # exit code that tells the app why the server stopped itself
STOP_NETWORK = 76  # a program of Studio had a connection outside this Mac
STOP_CHECK = 77  # the check itself did not work
LOG_LIMIT = 4 * 1024 * 1024  # bytes; then the log goes on in a new file
SAMPLE_ROW = 3600  # seconds; a socket check without a finding is written once per hour

# Tools a policy can grant (key `tools`, checked in scripts/studio_modes.py).
AUTOMATION = ("chat_image", "workflows", "schedules", "vision")  # off until the policy names them
MEDIA = ("image", "video", "audio", "adapters")  # on, unless the policy has a `tools` list without them
RENDER = re.compile(
    r"/api/(jobs(/varianten|/[^/]+/(erneut|final))?|images/[^/]+/(hochskalieren|aendern)|storyboards(/.*)?|nachtschicht(/[^/]+/jetzt)?"
    r"|workspace/(render|transform)(/.*)?)"
)


def mode():
    if os.environ.get("STUDIO_MODE") == "offline" and not MARKER.exists() and os.environ.get("STUDIO_ENTERPRISE") != "1":
        return "offline"
    return "enterprise" if enabled() else "standard"


def managed():
    return mode() == "enterprise"


def policy():
    return json.loads(os.environ.get("STUDIO_POLICY", "{}")) if managed() else {}


def tool_allowed(name):
    if not managed():
        return True
    cfg = policy()
    if cfg.get("profile") == "high":
        return False
    if name == "chat_image" and not tool_allowed("image"):
        return False  # an order from the chat is an image job like any other
    if "tools" in cfg or name in AUTOMATION:
        return name in cfg.get("tools", [])
    # An imported style changes a model. With a list of approved models it needs its own approval.
    return name in MEDIA and not (name == "adapters" and "models" in cfg)


def broker_key():
    if len(_broker_key) != 32:
        raise PermissionError("Missing broker credentials")
    return _broker_key


def downloads():
    cfg = policy()
    return cfg.get("downloads", []) if os.getenv("STUDIO_BROKER") and cfg.get("profile") != "high" else []


ACTIONS = ("standard", "offline", "enterprise", "lock", "backup", "restore")
_wanted = None  # Windows and Linux: what the page asked the app for, until the app has read it


def by_page():
    """On Windows and Linux the page asks this server for another mode, and the app polls for it.

    On the Mac the page talks to the app directly, and the app asks for a confirmation itself.
    """
    return not platform_support.IS_MACOS and os.getenv("STUDIO_UNIFIED") == "1"


def want(action):
    """Remember a request of the page. The supervisor decides later: policy, administrator, passphrase."""
    global _wanted
    if not by_page() or action not in ACTIONS or action == mode():
        raise ValueError(action)
    if action in ("lock", "backup", "restore") and not managed() or action == "backup" and not policy().get("backup"):
        raise ValueError(action)
    if action in ("standard", "offline", "enterprise") and os.getenv("STUDIO_PINNED") == "1":
        raise PermissionError(action)
    audit("switch", action=action)
    _wanted = action


def wanted():
    return _wanted


def state():
    cfg = policy()
    return dict(
        by_page=by_page(),
        mode=mode(),
        switchable=os.getenv("STUDIO_UNIFIED") == "1",
        pinned=os.getenv("STUDIO_PINNED") == "1",
        downloads=downloads(),
        profile=cfg.get("profile", mode()),
        sample=_last_sample,
        violations=_count,
        last_violation=_last_violation,
        # Only the unified app locks itself; the older Enterprise package has no timer.
        idle=cfg.get("idle_minutes", 5) if managed() and os.getenv("STUDIO_UNIFIED") == "1" else None,
        tools=[name for name in (*AUTOMATION, *MEDIA) if tool_allowed(name)],
        backup=bool(cfg.get("backup")),
        retention=cfg.get("retention_days", 0),
    )


def enabled():
    return (
        _session is not None
        or os.getenv("STUDIO_MODE") == "offline"
        or MARKER.exists()
        or os.environ.get("STUDIO_ENTERPRISE") == "1"
    )


def audit(event, **details):
    """Append one row to the chained security log. A row is written completely or not at all."""
    global _chain, _last_sample, _last_row, _count, _last_violation
    if _log is None:
        return
    with _audit_lock:
        row = dict(time=int(time.time()), event=event, **details)
        if _log_path and os.fstat(_log).st_size > LOG_LIMIT:
            _rotate()  # before this row is counted: the first row of the new file carries the count so far
        if event == "sample":
            quiet = _last_sample is not None and not details["violations"] and 0 <= row["time"] - _last_row < SAMPLE_ROW
            _last_sample = row["time"]
            if details["violations"]:
                _count += len(details["violations"])
                _last_violation = row["time"]
            if quiet:
                return
            _last_row = row["time"]
        _append(row)


def _append(row):
    global _chain
    digest = chain_hash(row, _chain)
    line = (json.dumps(dict(**row, chain=digest), separators=(",", ":")) + "\n").encode()
    size = os.fstat(_log).st_size
    try:
        if os.write(_log, line) != len(line):
            raise OSError("Audit write failed")
    except OSError:
        os.ftruncate(_log, size)
        raise
    _chain = digest


def _open_log(path):
    # Windows knows no O_NOFOLLOW (`initialize` refuses links) and would change the line ends without O_BINARY.
    special = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    return os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | special, 0o600)


def _set_aside(path, word):
    """Rename a log. Nothing is deleted, and the new file names the old one."""
    target = path.with_name(f"{path.stem}-{word}-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}")
    number = 1
    while target.exists():
        number += 1
        target = target.with_name(f"{path.stem}-{word}-{time.strftime('%Y%m%d-%H%M%S')}-{number}{path.suffix}")
    path.rename(target)
    return target.name


def _rotate():
    """Go on in a new file. Its first row carries the last checksum of the old one."""
    global _log
    if platform_support.IS_WINDOWS:  # an open file cannot be renamed there
        os.close(_log)
        _log = None
        try:
            name = _set_aside(_log_path, "until")
        finally:
            _log = _open_log(_log_path)
    else:
        name = _set_aside(_log_path, "until")
        old, _log = _log, _open_log(_log_path)
        os.close(old)
    _append(dict(time=int(time.time()), event="continued", previous=_chain, file=name, found=_count, found_at=_last_violation))


def chain_hash(row, previous):
    return hashlib.sha256((previous + json.dumps(row, sort_keys=True)).encode()).hexdigest()


class DamagedLog(PermissionError):
    """`tail` = only the last row is incomplete, as after a power cut. Otherwise a row was changed."""

    def __init__(self, path, line, tail):
        super().__init__(f"Security log damaged in line {line}: {path}")
        self.tail = tail


def _read_findings(row, first=False):
    """Count the nonlocal sockets a row of the log tells about."""
    global _count, _last_violation
    if first and row.get("event") in ("continued", "log_recovered"):
        # The first row of a new file carries what the files before it found
        _count, _last_violation = int(row.get("found") or 0), row.get("found_at")
    if row.get("event") == "sample" and row.get("violations"):
        _count += len(row["violations"])
        _last_violation = row["time"]


def verify_log(path):
    """The last checksum of the log. Also reads how many nonlocal sockets it knows about."""
    global _count, _last_violation
    previous, _count, _last_violation = "", 0, None
    if not path.exists():
        return previous
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            try:
                row = json.loads(line)
                tag = row.pop("chain", None)
                if number == 1 and row.get("event") == "continued":
                    previous = str(row["previous"])
                _read_findings(row, first=number == 1)
                previous = chain_hash(row, previous)
                if tag != previous or not line.endswith(b"\n"):
                    raise ValueError("chain")
            except (ValueError, AttributeError, KeyError, TypeError) as exc:
                rest = stream.readlines()
                for later in rest:  # the rows after the damaged one still count
                    with contextlib.suppress(ValueError, AttributeError, KeyError, TypeError):
                        _read_findings(json.loads(later))
                raise DamagedLog(path, number, not line.endswith(b"\n") and not rest) from exc
    return previous


def start_log(path):
    """Open the log and go on with its chain.

    An incomplete last row is an accident: the file is set aside and a new one starts. A changed row stops the
    Enterprise mode, because somebody may have edited the log. Offline has no such duty and starts a new file.
    """
    global _chain, _log, _log_path
    event = None
    try:
        _chain = verify_log(path)
    except DamagedLog as exc:
        if managed() and not exc.tail:
            raise
        _chain = ""
        event = dict(event="log_recovered", file=_set_aside(path, "damaged"), found=_count, found_at=_last_violation)
    _log, _log_path = _open_log(path), path
    if event:
        audit(**event)


def local(host):
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host in ("localhost", "127.0.0.1", "::1", "::ffff:127.0.0.1"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def network_hook(event, args):
    if event in ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg"):
        address = args[-1]
        if not isinstance(address, tuple) or local(address[0]):
            return
    elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo"):
        host = args[0]
        if local(host[0] if isinstance(host, tuple) else host):
            return
    else:
        return
    audit("blocked", operation=event)
    raise PermissionError(errno.EPERM, "Enterprise offline policy")


def check_sandbox():
    if not platform_support.IS_MACOS:
        return platform_support.check_network_lock()
    # UDP connect sets a peer without sending a datagram. Require kernel denial on both families.
    for family, address in [(socket.AF_INET, "192.0.2.1"), (socket.AF_INET6, "2001:db8::1")]:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            if probe.connect_ex((address, 443)) != errno.EPERM:
                raise RuntimeError("Enterprise network sandbox missing")
    guard_mac.check_sandbox(())


def initialize():
    global _session, _broker_key
    if not _session and MARKER.with_name("modes.lock").exists():
        platform_support.verify_mode_policy(mode(), policy())
    if not enabled() or _session:
        return
    os.umask(0o077)
    home = Path(os.environ["STUDIO_HOME"])
    token = os.environ.pop("STUDIO_ENTERPRISE_KEY", "")
    if token == "stdin":  # the Mac app: the list of processes would go on showing a key from the environment
        token = sys.stdin.readline(65).strip()
    if len(token) != 64 or not token.isalnum() or not token.isascii():
        raise RuntimeError("Use the managed launcher")
    if downloads():
        _broker_key = bytes.fromhex(os.environ.pop("STUDIO_BROKER_TOKEN", ""))
        broker_key()
    check_sandbox()
    if managed() and (not platform_support.encrypted_image(home) or platform_support.shared_folder(home) or home.is_symlink()):
        raise RuntimeError("An encrypted Studio volume is required")
    for key in (
        "STUDIO_MODELS_DIR",
        "STUDIO_MODEL_DIR",
        "STUDIO_ENGINE_BIN",
        "STUDIO_ENGINE_MODELS",
        "STUDIO_TRASH_DIR",
        "STUDIO_LAYOUT",
    ):
        # Offline works on the person's own folders, wherever they are. Only the encrypted volume allows no others.
        if managed() and key in os.environ:
            raise RuntimeError("Managed storage overrides are disabled")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / ("security-v2.jsonl" if managed() else "offline-security.jsonl")
    if path.is_symlink():
        raise PermissionError(path)
    start_log(path)
    sys.addaudithook(network_hook)
    _session = token
    cfg = policy()
    audit("started", pid=os.getpid(), mode=mode(), profile=cfg.get("profile", mode()),
          policy=hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16] if cfg else None)


def proof(nonce):
    """Shows the app that this server holds the key: HMAC-SHA-256 of 32 fresh random bytes of the app (as hex).

    None without a session or for anything else. Every program on the computer may ask, so the answer must say
    nothing about the key and be useless for the next question.
    """
    if not _session or not re.fullmatch(r"[0-9a-f]{64}", nonce):
        return None
    return hmac.new(_session.encode(), nonce.encode(), hashlib.sha256).hexdigest()


def require_online():
    if enabled():
        audit("online_denied")
        raise PermissionError(errno.EPERM, "Enterprise offline policy")


def authorized(headers):
    if not _session:
        return False
    values = [headers.get("x-studio-session", "")]
    values.extend(
        p.strip()[len("studio_session=") :]
        for p in headers.get("cookie", "").split(";")
        if p.strip().startswith("studio_session=")
    )
    return any(hmac.compare_digest(_session.encode(), v.encode()) for v in values)


def denied():
    """The text for a refused request: it names the mode the person is in."""
    return "security.enterprise" if managed() else "security.offline"


def blocked(method, path):
    path = path.rstrip("/").lower()
    if managed() and (
        path.startswith(("/api/wissen/durchsuchen", "/api/wissen/neu-indizieren"))
        or (path == "/api/wissen/ordner" or path.startswith("/api/wissen/ordner/"))
        and method == "POST"
    ):
        return True
    # The folders of the agent lie outside the encrypted volume, and no code of a model runs here (html_run.py)
    if managed() and (path == "/api/agent" or path.startswith(("/api/agent/", "/api/preview/"))):
        return True
    for prefix, name in [
        ("/api/workspace/schedules", "schedules"),
        ("/api/workspace/step", "workflows"),
        ("/api/workspace/vision/", "vision"),
        ("/api/workspace/audio/", "audio"),
        ("/api/diktat", "audio"),
        ("/api/workspace/adapter", "adapters"),
    ]:
        if path.startswith(prefix) and not tool_allowed(name):
            return True
    # Rendering stays readable (lists, results); video is checked in the tools, which know the kind of the job.
    if method == "POST" and RENDER.fullmatch(path) and not (tool_allowed("image") or path.startswith("/api/workspace/") and tool_allowed("video")):
        return True
    # A backup is a readable copy outside the encrypted volume. The page itself may load and explain that.
    if managed() and path.startswith("/api/backup/") and path not in ("/api/backup/cancel", "/api/backup/seen"):
        return True
    # Saved content of the interface stays on the encrypted volume in every profile. "high" knows no transfer of all chats
    # or of many images at once, and none of skills.
    if (managed() and policy().get("profile") == "high" and path != "/api/workspace/state"
            and (path.startswith(("/api/workspace/", "/api/videos", "/api/export", "/api/images/zip", "/api/chat-import", "/api/pack"))
                 or path.startswith("/api/skills/") and path.endswith(("/export", "/import")))):
        return True
    if path.startswith("/api/models/") and path.endswith(("/download", "/resume")) and path.split("/")[-2] in downloads():
        return False
    return (
        path == "/v1"
        or path.startswith(("/v1/", "/api/local-api", "/api/models/hub/", "/api/connections"))
        # Programs of the person with their own network access (connections.py)
        or path.startswith("/api/chats/") and path.split("/")[4:5] in (["connections"], ["calls"])
        or path.startswith("/api/update")
        and method != "GET"
        or path.startswith("/api/models/")
        and path.endswith(("/download", "/resume"))
    )


def app_gone():
    """The Mac app that started this server no longer runs (it crashed or was ended by force)."""
    pid = os.environ.get("CLOUDFREE_APP_PID", "")
    return pid.isdigit() and int(pid) > 1 and not platform_support.pid_alive(int(pid))


async def follow_app():
    """Standard mode: do not stay behind without a window, with a model in memory and the port taken."""
    while not app_gone():
        await asyncio.sleep(2)
    platform_support.request_shutdown()


async def monitor():
    global stop_code
    parent = os.getppid() if os.environ.get("CLOUDFREE_APP") else None
    failures = 0
    while True:
        if parent is not None and (parent <= 1 or parent != os.getppid()) or app_gone():
            platform_support.request_shutdown()
            return
        try:
            count, issues = await asyncio.to_thread(platform_support.enterprise_sockets, parent or os.getpid())
            for pid in {item["pid"] for item in issues} - {os.getpid(), parent}:
                platform_support.kill_now(pid)  # do not wait for the orderly end of the server
            audit("sample", processes=count, violations=issues)
            if issues:
                stop_code = STOP_NETWORK
                platform_support.request_shutdown()
                return
            failures = 0
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            failures += 1
            try:
                audit("sampling_failure")
            except OSError:
                failures = 3
            if failures >= 3:
                stop_code = STOP_CHECK
                platform_support.request_shutdown()
                return
        await asyncio.sleep(2)


# ---- models and tools: only approved and unchanged files --------------------------------
IGNORED = (".DS_Store",)  # the Finder leaves it in every folder it shows
_checked = {}  # path -> (identity of the file, checksum) of files this process has read completely


def refuse(kind, key, entry=None, **details):
    """Log the refusal without paths or user text, then stop with a sentence the person can act on."""
    audit("integrity_refused", kind=kind, model=entry.id if entry else "unlisted", reason=key)
    raise PermissionError(i18n.msg(f"enterprise.{key}", name=entry.name if entry else "", **details))


def _identity(path):
    info = path.stat()
    # Unlike the modification time, the change time also moves when a program sets the times back.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, platform_support.change_time(path)


def _unchanged(path, part):
    """The file is the one from the catalog. An untouched file is read only once per start."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size != part.size:
        return False
    before = _identity(path)
    known = before[-1] is not None  # without the change time, read the file every time
    if known and _checked.get(path) == (before, part.sha256):
        return True
    with path.open("rb") as stream:
        same = hashlib.file_digest(stream, "sha256").hexdigest() == part.sha256
    if same and _identity(path) == before:
        _checked[path] = (before, part.sha256)
        return True
    return False


def _approved_entries():
    """Installable entries of the catalog, which already leaves out what the policy does not list."""
    from . import catalog

    key = _platform()
    return [e for e in catalog.load().entries if not e.retired and e.offered(key)]


@functools.cache
def _platform():
    from . import catalog, hardware

    return "macos-arm64" if platform_support.IS_MACOS else catalog.platform_key(hardware.detect())


def _folders(entry):
    from . import config

    st = config.load_settings()
    return st, entry.install_dir(st.models_dir, st.engine_root, st.engine_models_dir)


def approved_folder(folder):
    """The approved catalog entry of a model folder on the encrypted volume, or None. Reads no file."""
    folder = Path(folder).resolve()
    for entry in _approved_entries():
        settings, target = _folders(entry)
        if entry.files and folder == target.resolve() and folder.is_relative_to(settings.home.resolve()):
            return entry
    return None


def usable(folder):
    """False if the policy does not approve the model in this folder. Outside Enterprise always True."""
    return not managed() or approved_folder(folder) is not None


def verify_folder(folder, role=None, hashes=True):
    """Every file of a model folder is approved and unchanged, and nothing else lies in it."""
    if not managed():
        return
    entry = approved_folder(folder)
    if entry is None or role and role not in entry.roles:
        refuse("model", "unlisted")
    folder = Path(folder).resolve()
    expected = {folder / f.path: f for f in entry.files if not f.unpack}
    for file in folder.rglob("*"):
        if file.is_symlink() or file.is_file() and file not in expected and file.name not in IGNORED:
            refuse("model", "extra_file", entry, file=file.name)
    if hashes and not all(_unchanged(file, part) for file, part in expected.items()):
        refuse("model", "changed", entry)
    audit("model_verified", model=entry.id)


def verify_chat(backend):
    if not managed():
        return
    path = getattr(backend, "model_path", None) or getattr(backend, "model_dir", None)
    if not path:
        refuse("model", "unlisted")
    entry = approved_folder(path)
    # llama.cpp checks the two files it opens itself, right before the start (verify_component).
    verify_folder(path, role="chat", hashes=entry is None or entry.backend != "llamacpp")


def verify_component(path):
    """One file of an approved catalog entry (weights, projector, image model)."""
    if not managed():
        return
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        refuse("component", "unlisted")
    resolved = path.resolve()
    for entry in _approved_entries():
        settings, _ = _folders(entry)
        for part in entry.files:
            target = entry.download_target(part, settings.models_dir, settings.engine_root, settings.engine_models_dir)
            if resolved == target.resolve() and resolved.is_relative_to(settings.home.resolve()):
                if not _unchanged(resolved, part):
                    refuse("component", "changed", entry)
                return
    refuse("component", "unlisted")


def verify_engine(binary):
    """Match the executable and its adjacent libraries against the pinned archive."""
    if not managed():
        return
    import tempfile
    from . import config, model_download

    settings = config.load_settings()
    resolved = Path(binary).resolve() if binary else None
    if not resolved or not resolved.is_file() or not resolved.is_relative_to(settings.engine_root):
        refuse("engine", "unlisted")
    for entry in _approved_entries():
        folder = entry.install_dir(settings.models_dir, settings.engine_root)
        if not entry.is_engine or not resolved.is_relative_to(folder):
            continue
        if not any(f.unpack for f in entry.files):
            verify_component(resolved)
            return
        with tempfile.TemporaryDirectory(dir=settings.work_dir) as stage:
            root = Path(stage)
            for part in entry.files:
                archive = entry.download_target(part, settings.models_dir, settings.engine_root)
                if not _unchanged(archive, part):
                    refuse("engine", "changed", entry)
                model_download.unpack(archive, part.unpack, root)
            if not (root / resolved.relative_to(folder)).is_file():
                refuse("engine", "extra_file", entry, file=resolved.name)
            for file in folder.rglob("*"):
                other = root / file.relative_to(folder)
                if file.is_symlink():
                    if not other.is_symlink() or file.readlink() != other.readlink() or not file.resolve().is_relative_to(folder):
                        refuse("engine", "changed", entry)
                elif file.is_file() and file.name not in (model_download.VARIANT_MARKER, *IGNORED):
                    if not other.is_file():
                        refuse("engine", "extra_file", entry, file=file.name)
                    with other.open("rb") as expected, file.open("rb") as actual:
                        if hashlib.file_digest(expected, "sha256").digest() != hashlib.file_digest(actual, "sha256").digest():
                            refuse("engine", "changed", entry)
            audit("engine_verified", model=entry.id)
            return
    refuse("engine", "unlisted")
