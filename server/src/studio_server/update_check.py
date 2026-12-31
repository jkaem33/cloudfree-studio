"""Update check and update, only when the person clicks (never automatic, never in the background).

Cloudfree Studio is offline. "Check for updates" (Settings › About & updates) is, like a model
download, an explicit action of the person: `POST /api/update/check` sends exactly one HTTPS
request to the GitHub releases API (`API_URL`) and nothing else. Nothing is checked at start,
on a timer, on focus or when a page opens; `GET /api/update` never touches the network.

What the request sends: `GET /repos/jkaem33/cloudfree-studio/releases/latest` with
`Accept: application/vnd.github+json` and `User-Agent: CloudfreeStudio/<version> (update
check)`. No cookies, no token (a `GITHUB_TOKEN` in the environment is ignored, `trust_env`
is off, so no proxy or .netrc credentials either), no redirects, at most 1 MiB of answer,
10 s timeout. While it runs, the peer address is in `UPDATE_REMOTES`, so the network
self-test counts it as the person's action, not as a finding.

A failed check is never "up to date": `check.state` is "error" with a code
(`offline`, `timeout`, `rate_limited`, `http`, `bad_response`) and `newer` is false.

The last check that worked is kept in `data/update-check.json` with the day this version first ran. After
`REMIND_AFTER` without a look, `status_view()` says so and the page asks once, without a network: only the
button in that notice asks GitHub. A ready-made app also gets the one file of the release that fits it.

Updating (`POST /api/update/apply`, only for git installs that sit exactly on a release tag
with a clean work tree) runs `setup.sh --update --tag vX.Y.Z --yes` (Windows:
`setup.ps1 -Update -Tag vX.Y.Z -Yes`) as a child process. The script fetches the tags,
checks out the tag and rebuilds dependencies and the interface; it never touches data,
media or models. Its output goes to `logs/update.log` and a short ring buffer; progress
comes from marker lines (`::step fetch|checkout|python|web`, `::previous <ref>`,
`::done <tag>`, `::uptodate <tag>`, `::error <code>`). Afterwards the server must restart:
`POST /api/update/restart` stops it gracefully and `main()` exits with `RESTART_EXIT_CODE`
(75), which the Mac app and the desktop shell take as "start me again".

While the script exchanges the files, `.git/studio-update` says so (see setup.sh). After a failure the page
offers the same version again, the one before it, and the restart: the start script completes the update or
goes back. If it went back, or could not do either, the file is still there and this module reports it, once
also outside the settings (`news()`).
"""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import re
import shutil
import subprocess
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from importlib import metadata
from pathlib import Path, PurePath
from typing import Any, Awaitable, Callable

import httpx

from . import i18n, platform_support
from .i18n import msg
from .model_download import ActiveRemotes
from .storage import read_json, write_json

log = logging.getLogger("studio.update")

REPO_SLUG = "jkaem33/cloudfree-studio"
REPO_URL = f"https://github.com/{REPO_SLUG}"
RELEASES_URL = f"{REPO_URL}/releases"
API_URL = f"https://api.github.com/repos/{REPO_SLUG}/releases/latest"
RELEASE_TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
REMIND_AFTER = timedelta(days=60)
# How a ready-made app was installed -> the end of its file name on the release page (release.yml, desktop.yml)
PACKAGES = {"mac": "-macOS-arm64.zip", "exe": "_x64-setup.exe", "msi": "_x64_en-US.msi",
            "appimage": "_amd64.AppImage", "deb": "_amd64.deb"}
CHECK_TIMEOUT = 10.0
MAX_BODY_BYTES = 1024 * 1024
MIN_CHECK_INTERVAL = 10.0
NOTES_MAX = 20_000
NAME_MAX = 200
LOG_TAIL = 40
LOG_LINE_MAX = 500
GIT_TIMEOUT = 10.0
# Install info (git calls) is cached this long
INSTALL_CACHE_SECONDS = 5.0
RESTART_EXIT_CODE = 75
UPDATE_LOG = "update.log"
# Output of the setup child: read in blocks (no readline limit), long lines are cut
READ_BLOCK = 65536
READ_PENDING_MAX = 65536
# Seconds between SIGTERM and SIGKILL when the setup child is stopped
STOP_GRACE_SECONDS = 5.0
# Exit codes of `setup --update` (scripts/ci/setup_update_smoke.sh checks them)
EXIT_CODES = (0, 2, 3, 4, 5, 6, 7)
STEPS = ("fetch", "checkout", "python", "web")
SHELLS = {"1": "mac-app", "desktop": "desktop"}

# Peers of a running update check (network self-test: the person's action, not a finding)
UPDATE_REMOTES = ActiveRemotes()

_restart_requested = False

i18n.register({
    "update.check_running": {"en": "An update check is already running.", "de": "Eine Update-Prüfung läuft schon."},
    "update.too_soon": {
        "en": "Checked just now. Wait a few seconds before checking again.",
        "de": "Gerade erst geprüft. Warte ein paar Sekunden, bevor du noch einmal prüfst.",
    },
    "update.cannot_apply": {
        "en": "This installation cannot update itself. Download the new version from the release page.",
        "de": "Diese Installation kann sich nicht selbst aktualisieren. Lade die neue Version von der Release-Seite.",
    },
    "update.check_first": {
        "en": "Check for updates first: only the newest version found by the last check can be installed.",
        "de": "Prüf zuerst auf Updates: Installieren lässt sich nur die neueste Version aus der letzten Prüfung.",
    },
    "update.busy": {
        "en": "Studio is busy (an answer, an image job, a model download or an update is running). Try again when it is done.",
        "de": "Studio ist beschäftigt (eine Antwort, ein Bildauftrag, ein Modell-Download oder ein Update läuft). "
              "Versuch es noch einmal, wenn das fertig ist.",
    },
    "update.nothing_to_restart": {
        "en": "There is no finished update that needs a restart.",
        "de": "Es gibt kein fertiges Update, das einen Neustart braucht.",
    },
    "update.locked": {
        "en": "An update changed Studio's files. Restart Studio before you start something new: "
              "Settings › About & updates.",
        "de": "Ein Update hat die Dateien von Studio geändert. Starte Studio neu, bevor du etwas Neues beginnst: "
              "Einstellungen › Über & Updates.",
    },
    "update.locked_short": {
        "en": "Waiting for the restart after the update",
        "de": "Wartet auf den Neustart nach dem Update",
    },
    "update.confirm": {"en": "Please confirm this step.", "de": "Bitte bestätige diesen Schritt."},
    "update.bad_tag": {"en": "That is not a release version.", "de": "Das ist keine Release-Version."},
    "update.restart_hint.auto": {
        "en": "\n  Restarting Cloudfree Studio after the update …",
        "de": "\n  Cloudfree Studio startet nach dem Update neu …",
    },
    "update.restart_hint.manual": {
        "en": "\n  Cloudfree Studio was updated and stops now. Start it again with ./start.sh (Windows: .\\start.ps1).",
        "de": "\n  Cloudfree Studio wurde aktualisiert und beendet sich jetzt. Starte es wieder mit ./start.sh "
              "(Windows: .\\start.ps1).",
    },
    "update.error.offline": {
        "en": "No connection to GitHub. Check the internet connection and try again.",
        "de": "Keine Verbindung zu GitHub. Prüf die Internetverbindung und versuch es noch einmal.",
    },
    "update.error.timeout": {
        "en": "GitHub did not answer in time. Try again later.",
        "de": "GitHub hat nicht rechtzeitig geantwortet. Versuch es später noch einmal.",
    },
    "update.error.rate_limited": {
        "en": "GitHub limits how often this check may run. Try again in an hour.",
        "de": "GitHub begrenzt, wie oft diese Prüfung laufen darf. Versuch es in einer Stunde noch einmal.",
    },
    "update.error.http": {
        "en": "GitHub answered with an error (HTTP {status}).",
        "de": "GitHub hat mit einem Fehler geantwortet (HTTP {status}).",
    },
    "update.error.bad_response": {
        "en": "The answer from GitHub could not be read.",
        "de": "Die Antwort von GitHub ließ sich nicht lesen.",
    },
    "update.reason.not_git": {
        "en": "This installation was not set up with git. Download new versions from the release page.",
        "de": "Diese Installation wurde nicht mit git eingerichtet. Lade neue Versionen von der Release-Seite.",
    },
    "update.reason.no_git": {
        "en": "git is not installed or not found, so Studio cannot update itself.",
        "de": "git ist nicht installiert oder wird nicht gefunden, daher kann sich Studio nicht selbst aktualisieren.",
    },
    "update.reason.not_on_release": {
        "en": "This is a development checkout (not exactly on a release version). Update it with git yourself.",
        "de": "Das ist ein Entwicklungsstand (nicht genau auf einer Release-Version). Aktualisier ihn selbst mit git.",
    },
    "update.reason.dirty": {
        "en": "Files in the installation folder were changed. Studio updates only an unchanged installation.",
        "de": "Dateien im Installationsordner wurden geändert. Studio aktualisiert nur eine unveränderte Installation.",
    },
    "update.reason.no_script": {
        "en": "The setup script is missing in the installation folder.",
        "de": "Das Setup-Skript fehlt im Installationsordner.",
    },
    "update.reason.unsupported": {
        "en": "Updating from the app is not available on this system.",
        "de": "Aktualisieren aus der App ist auf diesem System nicht verfügbar.",
    },
    "update.apply.failed": {
        "en": "The update failed (exit code {code}). See logs/update.log.",
        "de": "Das Update ist fehlgeschlagen (Exit-Code {code}). Details in logs/update.log.",
    },
    "update.apply.exit.3": {
        "en": "Files in the installation folder were changed, so nothing was updated.",
        "de": "Dateien im Installationsordner wurden geändert, daher wurde nichts aktualisiert.",
    },
    "update.apply.exit.4": {
        "en": "This installation is not on a release version (or git is missing), so nothing was updated.",
        "de": "Diese Installation steht nicht auf einer Release-Version (oder git fehlt), daher wurde nichts aktualisiert.",
    },
    "update.apply.exit.5": {
        "en": "The new version could not be downloaded from GitHub. Nothing was changed.",
        "de": "Die neue Version ließ sich nicht von GitHub laden. Nichts wurde geändert.",
    },
    "update.apply.exit.6": {
        "en": "This version was not found on GitHub. Nothing was changed.",
        "de": "Diese Version wurde auf GitHub nicht gefunden. Nichts wurde geändert.",
    },
    "update.apply.exit.7": {
        "en": "The new version could not be set up completely, often because the internet connection was gone for a moment.",
        "de": "Die neue Version ließ sich nicht fertig einrichten, oft weil kurz das Internet weg war.",
    },
    "update.apply.tools": {
        "en": "A helper program (uv) is too old for the new version. Nothing was changed. The log below says how to update it.",
        "de": "Ein Hilfsprogramm (uv) ist zu alt für die neue Version. Nichts wurde geändert. Im Protokoll unten "
              "steht, wie du es aktualisierst.",
    },
    "update.apply.rolled_back": {
        "en": "The update to version {version} did not work. Studio went back to version {previous} by itself.",
        "de": "Das Update auf Version {version} hat nicht geklappt. Studio ist von selbst zu Version {previous} zurückgegangen.",
    },
    "update.apply.unfinished": {
        "en": "The update to version {version} is not finished yet.",
        "de": "Das Update auf Version {version} ist noch nicht fertig.",
    },
})


class UpdateError(Exception):
    def __init__(self, status: int, key: str, **values: Any) -> None:
        self.status = status
        self.code = key
        self.detail = msg(key, **values)
        super().__init__(self.detail)


def restart_requested() -> bool:
    """POST /api/update/restart was accepted: main() exits with RESTART_EXIT_CODE."""
    return _restart_requested


def _set_restart(value: bool) -> None:
    global _restart_requested
    _restart_requested = value


def current_version() -> str:
    """Version of the running studio-server (installed metadata, else server/pyproject.toml)."""
    try:
        return metadata.version("studio-server")
    except metadata.PackageNotFoundError:
        pass
    try:
        text = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
        m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
        if m:
            return m.group(1)
    except OSError:
        pass
    return "0.0.0"


def version_tuple(value: str) -> tuple[int, int, int] | None:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", (value or "").strip())
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def is_release_tag(tag: Any) -> bool:
    return isinstance(tag, str) and RELEASE_TAG.fullmatch(tag) is not None


def shell_kind(env: dict[str, str] | None = None) -> str | None:
    """"mac-app" | "desktop" | None from CLOUDFREE_APP (set by the Mac app / desktop shell)."""
    value = (env if env is not None else os.environ).get("CLOUDFREE_APP")
    return SHELLS.get((value or "").strip())


def package_kind(os_name: str, shell: str | None, place: PurePath, env: Any) -> str | None:
    """How this ready-made app was installed (a key of PACKAGES), by the folder its server lies in."""
    if shell is None:
        return None
    if os_name == "macos":
        return "mac" if platform.machine() == "arm64" else None
    if os_name == "windows":
        roots = [env.get(name) for name in ("ProgramFiles", "ProgramW6432")]
        return "msi" if any(root and place.is_relative_to(root) for root in roots) else "exe"
    return "deb" if place.is_relative_to("/usr") else "appimage"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _past(value: Any) -> datetime | None:
    """A moment from the file. None for nonsense and for a moment still to come (the clock was wrong then)."""
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo and moment <= datetime.now(timezone.utc) + timedelta(minutes=5) else None


def _resolve(url: str) -> list[str]:
    """IP addresses of the URL's host (empty if the lookup fails; the request then fails too)."""
    import socket
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    host = parts.hostname
    if not host:
        return []
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80),
                                   type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return []
    return sorted({str(info[4][0]) for info in infos})


def _peer_host(response: httpx.Response) -> str | None:
    stream = response.extensions.get("network_stream")
    if stream is None:
        return None
    try:
        addr = stream.get_extra_info("server_addr")
    except Exception:  # noqa: BLE001 - only informative
        return None
    if isinstance(addr, tuple) and addr:
        return str(addr[0])
    return None


class UpdateManager:
    """State of the update check and of a running update (one per server)."""

    def __init__(
        self,
        *,
        logs_dir: Path,
        repo: Path | None = None,
        api_url: str = API_URL,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        busy: Callable[[], bool] | None = None,
        env: dict[str, str] | None = None,
        git: str | None | bool = True,
        os_name: str | None = None,
        command: Callable[[str], list[str]] | None = None,
        version: str | None = None,
        resolver: Callable[[str], list[str]] | None = None,
        store: Path | None = None,
    ) -> None:
        # server/src/studio_server/update_check.py -> the repository (or unpacked archive)
        self.repo = Path(repo) if repo is not None else Path(__file__).resolve().parents[3]
        self.logs_dir = Path(logs_dir)
        self.api_url = api_url
        self.transport = transport
        self.clock = clock
        # set by the app (Studio._update_busy) when not given
        self.busy = busy
        # also set by the app: waits for work nobody asked for, so that it is no reason to refuse
        self.before_busy: Callable[[], Awaitable[None]] | None = None
        self.env = env
        self.git = shutil.which("git") if git is True else (git or None)
        self.os_name = os_name or platform_support.os_name()
        self._command = command
        self.version = version or current_version()
        self.resolver = resolver or _resolve
        self.check: dict[str, Any] | None = None
        self._checking = False
        self._last_started: float | None = None
        self.store = store
        self._since = _now_iso()        # when this version first ran
        self._asked_at: str | None = None  # the last check that worked, or "Later"
        self._told: str | None = None      # the update that did not get to its end and that the person knows about
        self._quiet = False             # a check failed: enough for this run
        self._load()
        self._install: dict[str, Any] | None = None
        self._install_at = 0.0
        self.apply_state: dict[str, Any] = self._idle_apply()
        self._tail: deque[str] = deque(maxlen=LOG_TAIL)
        self._task: asyncio.Task | None = None
        self._proc: Any = None
        self._read_open_update()

    # ---- the last check ----------------------------------------------------------------------
    def _load(self) -> None:
        raw = read_json(self.store) if self.store is not None else None
        data = raw if isinstance(raw, dict) else {}
        check = data.get("check")
        if isinstance(check, dict) and check.get("state") == "ok" and is_release_tag(check.get("tag")) \
                and _past(check.get("checked_at")):
            self.check = {**check, "newer": self._newer(check["tag"]), "file": self._own_file(check.get("file"))}
        self._asked_at = data.get("asked_at") if _past(data.get("asked_at")) else None
        self._told = data.get("told")
        if data.get("version") == self.version and _past(data.get("since")):
            self._since = data["since"]
        elif self.store is not None:
            self._save()

    def _save(self) -> None:
        if self.store is None:
            return
        check = self.check if self.check and self.check["state"] == "ok" else None
        try:
            write_json(self.store, {"version": self.version, "since": self._since, "asked_at": self._asked_at,
                                    "told": self._told, "check": check})
        except OSError:
            log.warning("The result of the update check could not be saved")

    def _newer(self, tag: str) -> bool:
        current = version_tuple(self.version)
        return bool(current is not None and version_tuple(tag) > current)  # type: ignore[operator]

    @property
    def package(self) -> str | None:
        return package_kind(self.os_name, shell_kind(self.env), self.repo, os.environ if self.env is None else self.env)

    def _own_file(self, file: Any) -> dict[str, Any] | None:
        """The file of a release if it fits this app and lies at GitHub, else None (then the release page helps)."""
        end = PACKAGES.get(self.package or "")
        if not end or not isinstance(file, dict):
            return None
        name, url = file.get("name"), file.get("url")
        if not isinstance(name, str) or not name.endswith(end) or len(name) > NAME_MAX or not isinstance(url, str) \
                or not url.startswith(f"{RELEASES_URL}/download/") or any(c.isspace() for c in url):
            return None
        return {"name": name, "url": url}

    def remind(self) -> bool:
        """Nobody has looked for a new version for a long time (or this one is that old). No network."""
        from . import enterprise
        settled = self.apply_state["state"] == "idle" or self.apply_state["open"] == "back"
        if enterprise.enabled() or self._quiet or not settled:
            return False
        last = max((m for m in (_past(self._since), _past(self._asked_at)) if m), default=None)
        return last is not None and datetime.now(timezone.utc) - last > REMIND_AFTER

    def later(self) -> None:
        """The person looked, or closed one of the two notices (`remind`, `news`)."""
        self._asked_at = _now_iso()
        self._told = self._open_key() or self._told
        self._save()

    # ---- an update that did not get to its end -------------------------------------------------
    def _open_note(self) -> list[str] | None:
        """`<release> <last complete release> [failed|ready]`, left by setup and the start script."""
        try:
            words = (self.repo / ".git" / "studio-update").read_text(encoding="utf-8").split()
        except (OSError, UnicodeDecodeError):  # none, or .git is a file (a second checkout)
            return None
        return words if len(words) >= 2 and all(is_release_tag(tag) for tag in words[:2]) else None

    def _open_key(self) -> str | None:
        state = self.apply_state
        return f"{state['target']} {state['open']}" if state["open"] else None

    def news(self) -> dict[str, str] | None:
        """At the start an update was not complete, and nobody has been told yet: `how` is "back" or "unfinished"."""
        state = self.apply_state
        if self._open_key() in (None, self._told):
            return None
        return {"how": state["open"], "version": state["target"][1:], "previous": state["previous"][1:]}

    @property
    def goes_on(self) -> bool:
        """While an update runs: would the next start complete it? Not before the files are exchanged."""
        note = self._open_note()
        return self.apply_state["step"] in STEPS[1:] or note is not None and "failed" not in note

    def _read_open_update(self) -> None:
        words = self._open_note()
        if words is None:
            return
        went_back = words[2:] == ["failed"]
        if went_back and not self._newer(words[0]):
            return  # that version, or a later one, came another way
        self.apply_state.update(state="failed", target=words[0], previous=words[1], open="back" if went_back else "unfinished")

    @staticmethod
    def _idle_apply() -> dict[str, Any]:
        return {"state": "idle", "target": None, "previous": None, "step": None, "started_at": None,
                "finished_at": None, "error": None, "exit_code": None, "restart_needed": False, "open": None}

    # ---- install ---------------------------------------------------------------------------
    def _git(self, *args: str) -> subprocess.CompletedProcess[str] | None:
        if not self.git:
            return None
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
        try:
            return subprocess.run(
                [self.git, "-C", str(self.repo), *args],
                capture_output=True, text=True, timeout=GIT_TIMEOUT, env=env,
                stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
            )
        except (OSError, subprocess.SubprocessError):
            log.warning("git %s failed", args[0] if args else "")
            return None

    def script(self) -> Path:
        return self.repo / ("setup.ps1" if self.os_name == "windows" else "setup.sh")

    def detect_install(self) -> dict[str, Any]:
        """Install kind and whether "Update" may run (git calls, no network; call in a thread)."""
        shell = shell_kind(self.env)
        info: dict[str, Any] = {"kind": "archive", "can_apply": False, "reason": None, "head": None,
                                "shell": shell, "restart": "auto" if shell else "manual", "package": None}
        if not (self.repo / ".git").exists():
            info["reason"] = "not_git"
            info["package"] = self.package
            return info
        info["kind"] = "git"
        if self.os_name not in ("macos", "linux", "windows"):
            info["reason"] = "unsupported"
            return info
        if not self.git:
            info["reason"] = "no_git"
            return info
        tags = self._git("tag", "--points-at", "HEAD")
        if tags is None:
            info["reason"] = "no_git"
            return info
        release = [t.strip() for t in tags.stdout.splitlines() if is_release_tag(t.strip())] if tags.returncode == 0 else []
        if release:
            info["head"] = max(release, key=lambda t: version_tuple(t) or (0, 0, 0))
        if not self.script().is_file():
            info["reason"] = "no_script"
            return info
        if info["head"] is None:
            info["reason"] = "not_on_release"
            return info
        status = self._git("status", "--porcelain", "--untracked-files=no")
        if status is None or status.returncode != 0 or status.stdout.strip():
            info["reason"] = "dirty"
            return info
        info["can_apply"] = True
        return info

    async def install(self, refresh: bool = False) -> dict[str, Any]:
        """Cached install info; not refreshed while an update runs (git is busy then)."""
        stale = self._install is None or self.clock() - self._install_at > INSTALL_CACHE_SECONDS
        if (refresh or stale) and self.apply_state["state"] != "running":
            self._install = await asyncio.to_thread(self.detect_install)
            self._install_at = self.clock()
        assert self._install is not None or self.apply_state["state"] == "running"
        return dict(self._install or {"kind": "git", "can_apply": False, "reason": None, "head": None,
                                      "shell": shell_kind(self.env), "restart": "manual", "package": None})

    # ---- views -----------------------------------------------------------------------------
    async def view(self, refresh: bool = False) -> dict[str, Any]:
        install = await self.install(refresh=refresh)
        return {
            "current": self.version,
            "repo_url": REPO_URL,
            "releases_url": RELEASES_URL,
            "install": install,
            "check": self._check_view(),
            "apply": {**self.apply_state, "log_tail": list(self._tail),
                      "error": self._apply_error(), "locked": self.locked, "retry": self.retry, "back": self.back},
        }

    def status_view(self) -> dict[str, Any]:
        """Cheap block for /api/status (no git, no network)."""
        return {"apply": self.apply_state["state"], "locked": self.locked, "remind": self.remind(), "news": self.news()}

    def _check_view(self) -> dict[str, Any] | None:
        if self.check is None:
            return None
        out = dict(self.check)
        err = out.get("error")
        if isinstance(err, dict):
            # localized in the language of this request
            key = f"update.error.{err['code']}"
            out["error"] = {**err, "detail": msg(key, status=err.get("status") or "")}
        return out

    def _apply_error(self) -> str | None:
        state = self.apply_state
        code = state.get("exit_code")
        if state["state"] != "failed":
            return None
        if state["open"]:
            return msg("update.apply.rolled_back" if state["open"] == "back" else "update.apply.unfinished",
                       version=state["target"][1:], previous=state["previous"][1:])
        if code == 7 and not self.locked:
            return msg("update.apply.tools")
        if isinstance(code, int) and i18n.has(f"update.apply.exit.{code}"):
            return msg(f"update.apply.exit.{code}")
        return msg("update.apply.failed", code=code if code is not None else "?")

    # ---- check -----------------------------------------------------------------------------
    async def run_check(self) -> dict[str, Any]:
        from . import enterprise
        enterprise.require_online()
        if self._checking:
            raise UpdateError(409, "update.check_running")
        now = self.clock()
        if self._last_started is not None and now - self._last_started < MIN_CHECK_INTERVAL:
            raise UpdateError(429, "update.too_soon")
        self._checking = True
        self._last_started = now
        try:
            self.check = await self._fetch()
        finally:
            self._checking = False
        state = self.check["state"]
        if state == "ok":
            self.later()
        else:
            self._quiet = True
        code = (self.check.get("error") or {}).get("code")
        log.info("Update check: %s%s", state, f" ({code})" if code else f", latest {self.check.get('latest')}")
        return await self.view()

    def _error(self, code: str, status: int | None = None) -> dict[str, Any]:
        return {"state": "error", "checked_at": _now_iso(), "latest": None, "tag": None, "name": None,
                "published_at": None, "url": None, "notes": "", "newer": False, "file": None,
                "error": {"code": code, "status": status}}

    async def _fetch(self) -> dict[str, Any]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"CloudfreeStudio/{self.version} (update check)",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        peer: str | None = None
        # The addresses of the API host count as the person's action for the whole request
        # (resolved up front: the actual peer is only known once the answer has started)
        resolved = await asyncio.to_thread(self.resolver, self.api_url)
        for ip in resolved:
            UPDATE_REMOTES.add(ip)
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(CHECK_TIMEOUT),
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
            ) as client:
                async with asyncio.timeout(CHECK_TIMEOUT + 2):
                    async with client.stream("GET", self.api_url, headers=headers) as response:
                        peer = _peer_host(response)
                        if peer:
                            UPDATE_REMOTES.add(peer)
                        status = response.status_code
                        if status == 429 or (status == 403 and response.headers.get("x-ratelimit-remaining") == "0"):
                            return self._error("rate_limited", status)
                        if status != 200:
                            return self._error("http", status)
                        body = bytearray()
                        async for block in response.aiter_bytes():
                            body += block
                            if len(body) > MAX_BODY_BYTES:
                                return self._error("bad_response", status)
        except (httpx.TimeoutException, TimeoutError):
            return self._error("timeout")
        except (httpx.ConnectError, httpx.NetworkError, httpx.RemoteProtocolError, httpx.ProxyError,
                httpx.UnsupportedProtocol):
            return self._error("offline")
        except httpx.HTTPError:
            return self._error("offline")
        finally:
            if peer:
                UPDATE_REMOTES.remove(peer)
            for ip in resolved:
                UPDATE_REMOTES.remove(ip)
        return self._parse(bytes(body))

    def _parse(self, body: bytes) -> dict[str, Any]:
        import json

        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return self._error("bad_response")
        if not isinstance(data, dict):
            return self._error("bad_response")
        tag = data.get("tag_name")
        url = data.get("html_url")
        if not is_release_tag(tag) or not isinstance(url, str) or not url.startswith(RELEASES_URL + "/") \
                or any(c.isspace() for c in url) or data.get("draft") or data.get("prerelease"):
            return self._error("bad_response")
        name = data.get("name")
        published = data.get("published_at")
        notes = data.get("body")
        assets = data.get("assets")
        files = (self._own_file({"name": a.get("name"), "url": a.get("browser_download_url")})
                 for a in (assets if isinstance(assets, list) else ()) if isinstance(a, dict))
        return {
            "state": "ok",
            "checked_at": _now_iso(),
            "latest": tag[1:],
            "tag": tag,
            "name": name[:NAME_MAX] if isinstance(name, str) else None,
            "published_at": published if isinstance(published, str) and len(published) <= 40 else None,
            "url": url,
            "notes": notes[:NOTES_MAX] if isinstance(notes, str) else "",
            "newer": self._newer(tag),
            "file": next((f for f in files if f), None),
            "error": None,
        }

    # ---- apply -----------------------------------------------------------------------------
    def command(self, tag: str) -> list[str]:
        if self._command is not None:
            return self._command(tag)
        if self.os_name == "windows":
            return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.script()),
                    "-Update", "-Tag", tag, "-Yes"]
        return ["bash", str(self.script()), "--update", "--tag", tag, "--yes"]

    @property
    def running(self) -> bool:
        return self.apply_state["state"] == "running"

    @property
    def locked(self) -> bool:
        """The files on disk may no longer match the running server: start no new work.

        From the start of `setup --update` until the restart: the checkout replaces the
        code (new worker processes would import it), `uv sync` replaces site-packages
        (lazy imports of the old server would mix versions). A failed update counts too
        once the checkout step has passed (exit 7: new code, dependencies not finished).
        """
        state = self.apply_state
        if state["state"] == "running":
            return True
        if state["state"] == "done":
            return bool(state.get("restart_needed"))
        return state["state"] == "failed" and state.get("step") in ("python", "web")

    @property
    def retry(self) -> str | None:
        """After a failure: the version to try once more."""
        return self.apply_state["target"] if self.apply_state["state"] == "failed" else None

    @property
    def back(self) -> str | None:
        """After a failure that left files of the new version: the last version that was complete."""
        state = self.apply_state
        previous = state["previous"]
        left = self.locked or state["open"] == "unfinished"
        return previous if self.retry and left and is_release_tag(previous) and previous != state["target"] else None

    async def start_apply(self, tag: str) -> dict[str, Any]:
        from . import enterprise
        enterprise.require_online()
        if not is_release_tag(tag):
            raise UpdateError(422, "update.bad_tag")
        if self.running:
            raise UpdateError(409, "update.busy")
        install = await self.install(refresh=True)
        if self.before_busy is not None:
            await self.before_busy()
        if self.running:  # again: a second call may have started while this one waited
            raise UpdateError(409, "update.busy")
        if not install.get("can_apply"):
            raise UpdateError(409, "update.cannot_apply")
        check = self.check
        found = check is not None and check.get("state") == "ok" and check.get("tag") == tag and check.get("newer")
        if not found and tag not in (self.retry, self.back):
            raise UpdateError(409, "update.check_first")
        if self.busy is not None and self.busy():
            raise UpdateError(409, "update.busy")
        self._tail.clear()
        if self._told:
            self._told = None  # how this try ends is news again
            self._save()
        self.apply_state = {**self._idle_apply(), "state": "running", "target": tag,
                            "previous": install.get("head"), "started_at": _now_iso()}
        self._task = asyncio.create_task(self._apply(tag), name="studio-update")
        return await self.view()

    def _log_line(self, line: str) -> None:
        line = line[:LOG_LINE_MAX]
        self._tail.append(line)
        try:
            self.logs_dir.mkdir(parents=True, exist_ok=True)
            path = self.logs_dir / UPDATE_LOG
            new = not path.exists()
            with path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            if new:
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
        except OSError:
            log.warning("Could not write the update log")

    def _marker(self, line: str) -> None:
        if not line.startswith("::"):
            return
        word, _, value = line[2:].partition(" ")
        value = value.strip()
        if word == "step" and value in STEPS:
            self.apply_state["step"] = value
        elif word == "previous" and value:
            self.apply_state["previous"] = value[:100]
        elif word == "done":
            self.apply_state["restart_needed"] = True
        elif word == "uptodate":
            self.apply_state["restart_needed"] = False

    async def _apply(self, tag: str) -> None:
        cmd = self.command(tag)
        env = {**os.environ, "STUDIO_UPDATE_FROM_APP": "1"}
        self._log_line(f"--- {_now_iso()} update to {tag} ---")
        code: int | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=str(self.repo), env=env,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                # own process group: stopping reaches git, uv, npm and vite too (SEC-3)
                **platform_support.popen_group_kwargs(),
            )
            self._proc = proc
            assert proc.stdout is not None
            await self._read_output(proc.stdout)
            code = await proc.wait()
        except asyncio.CancelledError:
            await self._stop_proc()
            self.apply_state.update(state="failed", exit_code=None, finished_at=_now_iso())
            self._proc = None
            raise
        except OSError as exc:
            log.warning("Update could not start: %s", exc)
            self._log_line(f"Could not start: {type(exc).__name__}")
            code = None
        except Exception:  # noqa: BLE001 - never leave the state at "running"
            log.exception("Update to %s: reading its output failed", tag)
            self._log_line("Update stopped: its output could not be read")
            await self._stop_proc()
            code = None
        finally:
            self._proc = None
        self.apply_state["exit_code"] = code
        self.apply_state["finished_at"] = _now_iso()
        if code == 0:
            self.apply_state["state"] = "done"
            log.info("Update to %s finished (restart needed: %s)", tag, self.apply_state["restart_needed"])
        else:
            self.apply_state["state"] = "failed"
            self.apply_state["restart_needed"] = False
            log.warning("Update to %s failed with exit code %s", tag, code)
        self._install = None  # the checkout changed: detect again

    async def _read_output(self, stream: asyncio.StreamReader) -> None:
        """Lines of the child's output, split at line breaks (\\n, \\r), read in blocks.

        No readline(): a progress line without a line break (npm, vite) longer than the
        stream limit would raise there and end the task with the state left at "running".
        Over-long lines are cut to LOG_LINE_MAX by _log_line.
        """
        pending = b""
        while True:
            block = await stream.read(READ_BLOCK)
            if not block:
                break
            pending += block
            parts = re.split(rb"\r\n|\r|\n", pending)
            pending = parts.pop()
            if len(pending) > READ_PENDING_MAX:
                # a very long line without a break: log its start, drop the rest of it
                parts.append(pending[:READ_PENDING_MAX])
                pending = b""
            for raw in parts:
                self._line(raw)
        if pending:
            self._line(pending)

    def _line(self, raw: bytes) -> None:
        line = raw.decode("utf-8", errors="replace")
        if not line.strip():
            return
        self._log_line(line)
        self._marker(line)

    async def _stop_proc(self) -> None:
        """Stop the setup child and everything it started (git, uv, npm, vite)."""
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        try:
            await platform_support.terminate_tree_async(proc, STOP_GRACE_SECONDS)
        except (ProcessLookupError, OSError):
            pass

    async def wait(self) -> None:
        """Tests: wait until a running update has ended."""
        if self._task is not None:
            await asyncio.shield(self._task)

    def request_restart(self) -> str:
        """Mark the restart; the caller stops the server. Returns "auto" or "manual"."""
        if self.apply_state["state"] != "done" and not self.locked or self.running:
            raise UpdateError(409, "update.nothing_to_restart")
        mode = "auto" if shell_kind(self.env) else "manual"
        _set_restart(True)
        return mode

    async def close(self) -> None:
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001
                pass


# ---- no new work between `setup --update` and the restart ----------------------------------
# Methods that read only; everything else may start work (answers, image jobs, downloads,
# dictation, document extraction, settings that wake background work).
_SAFE_METHODS = frozenset({"GET", "HEAD"})
# Still allowed while locked: the update routes themselves (restart!) and the desktop
# shell's graceful stop
# Saving the workspace starts no work and must still succeed right before the restart
# Loading ahead of a question has its own gate, whose answer is never an error
LOCK_ALLOWED_PREFIXES = ("/api/update", "/api/app/shutdown", "/api/workspace/state", "/api/llm/preload")


class UpdateLockMiddleware:
    """Pure ASGI: while `locked()` is true, refuse /api requests that may start new work.

    409 {"detail", "code": "update.locked"}. Reading requests and the update routes go
    through. /v1 is checked in local_api.py after the token (503 "update_pending"), so a
    switched-off local API still looks absent.
    """

    def __init__(self, app: Any, locked: Callable[[], bool]) -> None:
        self.app = app
        self.locked = locked

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or scope.get("method", "GET") in _SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        if not path.startswith("/api/") or path.startswith(LOCK_ALLOWED_PREFIXES) or not self.locked():
            await self.app(scope, receive, send)
            return
        import json

        body = json.dumps({"detail": msg("update.locked"), "code": "update.locked"}).encode("utf-8")
        await send({"type": "http.response.start", "status": 409, "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"cache-control", b"no-store"),
        ]})
        await send({"type": "http.response.body", "body": body})
