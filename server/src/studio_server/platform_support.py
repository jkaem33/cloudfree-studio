"""Platform layer: everything that differs between macOS, Linux and Windows.

The rest of the server asks this module instead of checking `sys.platform` itself:
which operating system runs, where the data folder lives by default, how child
processes are started and stopped, how the computer is kept awake, how power,
memory and disk are read, where the Trash is, how the single-instance lock works,
and how the desktop shell asks the server to stop.

Rules:

- Pure standard library. `fcntl`, `msvcrt`, `winreg` and `ctypes.windll` are imported
  lazily, only inside the branch of their operating system, so this module imports
  on every platform. Nothing here imports `mlx`.
- On macOS every function gives exactly the result the code had before 2.0 (the
  macOS branches were moved here verbatim from `__init__.py`, `engine.py`,
  `llm_llamacpp.py` and `model_download.py`).
- Best-effort functions never raise: they log at debug level and return None/False.
- Functions read the module globals `OS` / `IS_*` on every call, so tests can simulate
  another operating system with `simulate_os("windows")` and run the Windows branch
  against fake system calls (`_winapi()` is the single seam for ctypes calls).
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import locale
import logging
import ntpath
import os
import platform
import plistlib
import queue
import re
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePath
from typing import Any, Callable, Iterator, Mapping, NamedTuple, Protocol
from urllib.parse import quote

log = logging.getLogger("studio.platform")

# "No space left": the drive is full, or the person's share of it (quota)
DISK_FULL = tuple(getattr(errno, name) for name in ("ENOSPC", "EDQUOT") if hasattr(errno, name))

GiB = 1024**3


def disk_full(exc: BaseException) -> bool:
    return isinstance(exc, OSError) and exc.errno in DISK_FULL


def _detect_os(plat: str | None = None) -> str:
    p = sys.platform if plat is None else plat
    if p == "darwin":
        return "macos"
    if p.startswith("linux"):
        return "linux"
    if p == "win32":
        return "windows"
    return "other"


OS: str = _detect_os()
IS_MACOS: bool = OS == "macos"
IS_LINUX: bool = OS == "linux"
IS_WINDOWS: bool = OS == "windows"


def os_name() -> str:
    """"macos" | "linux" | "windows" | "other" (reads the module global, see simulate_os)."""
    return OS


@contextlib.contextmanager
def simulate_os(name: str) -> Iterator[None]:
    """Test helper: run the branches of another operating system (`OS` and all `IS_*`).

    Only the decisions of this module change; real system calls of the simulated
    system must be faked by the test (`_winapi`, `subprocess.run`, file trees).
    """
    global OS, IS_MACOS, IS_LINUX, IS_WINDOWS
    saved = (OS, IS_MACOS, IS_LINUX, IS_WINDOWS)
    OS, IS_MACOS, IS_LINUX, IS_WINDOWS = name, name == "macos", name == "linux", name == "windows"
    try:
        yield
    finally:
        OS, IS_MACOS, IS_LINUX, IS_WINDOWS = saved


def script_command(name: str) -> str:
    """What the person types in the installation folder to run one of our scripts ("start", "setup")."""
    return f".\\{name}.ps1" if IS_WINDOWS else f"./{name}.sh"


def system_language() -> str | None:
    """The language this computer is set to, like "de_DE" or "de-DE". None: it does not say."""
    try:
        if IS_WINDOWS:
            return locale.windows_locale.get(_winapi().ui_language())
        if IS_MACOS:  # a program that Finder starts has no LANG
            with (Path.home() / "Library/Preferences/.GlobalPreferences.plist").open("rb") as file:
                return str(plistlib.load(file)["AppleLanguages"][0])
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        log.debug("The language of the computer could not be read", exc_info=True)
    value = next((v for v in map(os.environ.get, ("LC_ALL", "LC_MESSAGES", "LANG")) if v), "")
    if not value or value.split(".")[0] in ("C", "POSIX"):
        return None
    return os.environ.get("LANGUAGE", "").split(":")[0] or value  # as gettext reads them


def apple_silicon() -> bool:
    """A Mac with Apple silicon (the only platform for MLX, Draw Things and Whisper)."""
    return OS == "macos" and sys.platform == "darwin" and platform.machine().lower() in ("arm64", "aarch64")


def mlx_supported() -> bool:
    """Gate for everything MLX: chat on MLX and, on the Mac, helper model, image descriptions and dictation."""
    return apple_silicon()


def small_model_runtime() -> str | None:
    """What runs the small models (helper, image descriptions, dictation) on this computer.

    "mlx": Mac with Apple silicon. "cpu": Windows, Linux and a Mac with an Intel processor, llama.cpp
    and sherpa-onnx on the processor, which leaves the graphics memory to chat and images. None: nowhere else.
    """
    if mlx_supported():
        return "mlx"
    return "cpu" if IS_WINDOWS or IS_LINUX or IS_MACOS else None


def exe(name: str) -> str:
    """Program name as found on disk: "sd-cli" -> "sd-cli.exe" on Windows, unchanged elsewhere."""
    if IS_WINDOWS and not name.lower().endswith(".exe"):
        return name + ".exe"
    return name


# ---- Paths in data files and messages ------------------------------------------------
def relative_key(path: str | os.PathLike[str], base: str | os.PathLike[str]) -> str | None:
    """`path` relative to `base` with "/" as the separator on every OS ("models/a.ckpt").

    None if `path` is not inside `base`. Keys in data files (model manifest, verified
    downloads, knowledge index) and paths shown to people use this form, so records stay
    the same on macOS, Linux and Windows and a folder copied between them keeps working.
    """
    p = path if isinstance(path, PurePath) else Path(path)
    try:
        return p.relative_to(base).as_posix()
    except ValueError:
        return None


def path_key(path: str | os.PathLike[str], base: str | os.PathLike[str]) -> str:
    """`relative_key`, or the whole path with "/" when it lies outside `base`."""
    rel = relative_key(path, base)
    if rel is not None:
        return rel
    return (path if isinstance(path, PurePath) else Path(path)).as_posix()


def stored_key(key: str, sep: str = os.sep) -> str:
    """A path key read back from a data file, in the "/" form of `path_key`.

    Only Windows builds could have written "\\" (before keys were normalised); on macOS
    and Linux "\\" is a valid character in a file name and stays untouched.
    """
    return key.replace("\\", "/") if sep == "\\" else key


# A cloud client lists the file but has not downloaded it: reading would fetch it
SF_DATALESS = getattr(stat, "SF_DATALESS", 0x40000000)  # macOS
_WIN_ONLINE = 0x1000 | 0x40000 | 0x400000  # FILE_ATTRIBUTE_OFFLINE, _RECALL_ON_OPEN, _RECALL_ON_DATA_ACCESS


def only_online(st: os.stat_result) -> bool:
    """Is this file only in the cloud (iCloud, OneDrive …) and not on this computer? `st`: from lstat or fstat."""
    return bool(getattr(st, "st_flags", 0) & SF_DATALESS or getattr(st, "st_file_attributes", 0) & _WIN_ONLINE)


# ---- Home folder ---------------------------------------------------------------------
LEGACY_HOME = "~/Projekte/studio"
WINDOWS_HOME_NAME = "CloudfreeStudio"
LINUX_HOME_NAME = "cloudfree-studio"
# A Linux folder with one of these is a v1.0 install that keeps its place
_LEGACY_MARKERS = ("data", "daten", "models", "modelle")


def default_home(plain: bool = False) -> Path:
    """STUDIO_HOME, else the default data folder of this operating system. `plain`: without STUDIO_HOME.

    1. `STUDIO_HOME` set and not empty: that folder.
    2. macOS: `~/Projekte/studio` (as since 1.0).
    3. Windows: `%LOCALAPPDATA%\\CloudfreeStudio`.
    4. Linux: `~/Projekte/studio` if it already holds `data/`, `daten/`, `models/` or
       `modelle/` (installs of 1.0 keep working), else
       `${XDG_DATA_HOME:-~/.local/share}/cloudfree-studio`.
    `setup.sh`, `setup.ps1` and the desktop shell implement the same rule.
    """
    explicit = "" if plain else os.environ.get("STUDIO_HOME")
    if explicit:
        return Path(explicit).expanduser()
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
        return root / WINDOWS_HOME_NAME
    if IS_LINUX:
        legacy = Path(LEGACY_HOME).expanduser()
        if any((legacy / name).is_dir() for name in _LEGACY_MARKERS):
            return legacy
        xdg = os.environ.get("XDG_DATA_HOME") or ""
        # The XDG spec ignores relative values
        data = Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home() / ".local" / "share"
        return data / LINUX_HOME_NAME
    return Path(LEGACY_HOME).expanduser()


# ---- Subprocesses ----------------------------------------------------------------------
# Numeric values (not subprocess.*), so the Windows branch can be tested on other systems
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
STILL_ACTIVE = 259
_TASKKILL_TIMEOUT = 15.0


def no_window_kwargs() -> dict[str, Any]:
    """Popen/run kwargs for short probes: no console window flashes up on Windows."""
    if IS_WINDOWS:
        return {"creationflags": CREATE_NO_WINDOW}
    return {}


def popen_group_kwargs() -> dict[str, Any]:
    """Popen kwargs for long-running children (llama-server, sd-cli, systemd-inhibit).

    POSIX: an own session/process group, so stopping reaches the whole tree.
    Windows: an own process group (Ctrl+C in the server's console does not hit the
    child directly; the server stops it in order) and no console window.
    """
    if IS_WINDOWS:
        return {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW}
    return {"start_new_session": True}


class PipeReader:
    """Reads a pipe with a time limit, for the JSON lines between Studio and its worker processes.

    POSIX: select(). Windows: select() takes only sockets there, so a thread reads the pipe. It
    has its own copy of the file descriptor: closing the pipe never waits for it.

    `ahead=False` for a process that reads its own standard input: on Windows, loading a library
    (numpy, sherpa-onnx) asks for the type of that handle and waits for as long as another thread
    is reading from it. So the thread only reads while somebody waits in `read`.
    """

    def __init__(self, fd: int, ahead: bool = True) -> None:
        self.fd = fd
        self._wanted = None if ahead else threading.Semaphore(0)
        self._asked = False
        self._chunks: queue.SimpleQueue[bytes] | None = None
        self._ended = False
        if IS_WINDOWS:
            self._chunks = queue.SimpleQueue()
            threading.Thread(target=self._pump, args=(os.dup(fd), self._chunks, self._wanted), name="studio-pipe", daemon=True).start()

    @staticmethod
    def _pump(fd: int, chunks: queue.SimpleQueue[bytes], wanted: threading.Semaphore | None) -> None:
        try:
            while (wanted is None or wanted.acquire()) and (chunk := os.read(fd, 65536)):
                chunks.put(chunk)
        except OSError:
            log.debug("The pipe broke", exc_info=True)
        finally:
            os.close(fd)
            chunks.put(b"")

    def read(self, timeout: float | None) -> bytes | None:
        """The next bytes, b"" at the end, None if nothing came in time (`timeout=None`: wait)."""
        if self._chunks is None:
            ready, _, _ = select.select([self.fd], [], [], timeout)
            return os.read(self.fd, 65536) if ready else None
        if self._ended:
            return b""
        if self._wanted is not None and not self._asked:
            self._asked = True
            self._wanted.release()
        try:
            chunk = self._chunks.get(timeout=timeout) if timeout is None or timeout > 0 else self._chunks.get_nowait()
        except queue.Empty:
            return None
        self._ended, self._asked = not chunk, False
        return chunk


def pid_alive(pid: int) -> bool:
    """Does the process live? POSIX: `kill(pid, 0)` (PermissionError = alive, foreign user).

    Windows: OpenProcess + GetExitCodeProcess == STILL_ACTIVE. Never `os.kill(pid, 0)`
    there: signal 0 is CTRL_C_EVENT on Windows and would interrupt the process group.
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if IS_WINDOWS:
        try:
            return bool(_winapi().pid_alive(pid))
        except Exception:  # noqa: BLE001
            log.debug("pid_alive(%s) failed", pid, exc_info=True)
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _ps_binary() -> str:
    return "/bin/ps" if os.path.exists("/bin/ps") else "ps"


def _ps_field(pid: int, field_name: str) -> str:
    try:
        out = subprocess.run(
            [_ps_binary(), "-o", f"{field_name}=", "-p", str(pid)],
            capture_output=True, text=True, timeout=3, check=False, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip()


def process_identity(pid: int) -> dict[str, str]:
    """{"lstart", "comm"} of a running process; "" when unknown.

    Tells a process apart from a later one with the same PID (for orphan PID files).
    POSIX: `ps -o lstart=` and `ps -o comm=`. Windows: the creation time (FILETIME as a
    decimal string) and the full image path.
    """
    if IS_WINDOWS:
        try:
            api = _winapi()
            return {"lstart": api.process_start(pid) or "", "comm": api.process_image(pid) or ""}
        except Exception:  # noqa: BLE001
            log.debug("process_identity(%s) failed", pid, exc_info=True)
            return {"lstart": "", "comm": ""}
    return {"lstart": _ps_field(pid, "lstart"), "comm": _ps_field(pid, "comm")}


def process_is_own_account(pid: int) -> bool:
    """Does the process run in the account of this one? What the system does not say is a no."""
    try:
        if IS_WINDOWS:
            from . import guard_windows
            return guard_windows.win32().own_account(pid)
        me = str(os.getuid())
        if IS_LINUX:
            # Only "\n" ends a line here: a program chooses its own name, which stands in the first one
            lines = Path(f"/proc/{int(pid)}/status").read_bytes().split(b"\n")
            owner = next(line for line in lines if line.startswith(b"Uid:"))
            return set(owner.decode().split()[1:4]) == {me}  # real, effective, saved
        return all(_ps_field(pid, name) == me for name in ("uid", "ruid"))
    except Exception:  # noqa: BLE001
        log.debug("process_is_own_account(%s) failed", pid, exc_info=True)
        return False


def _program_name(comm: str) -> str:
    return ntpath.basename(comm) if IS_WINDOWS else Path(comm).name


def same_process(pid: int, recorded: Mapping[str, Any], binary_name: str | None = None) -> bool:
    """Is the living process `pid` the one a PID file recorded?

    Recorded start time -> equal start time. Else recorded program (`comm`) -> equal
    program. Else the program's file name equals `recorded["binary"]` (or `binary_name`).
    Windows compares program names case-insensitively.
    """
    ident = process_identity(pid)
    if recorded.get("lstart"):
        return bool(ident["lstart"]) and ident["lstart"] == recorded.get("lstart")
    comm = ident["comm"]
    if not comm:
        return False
    if recorded.get("comm"):
        want = str(recorded.get("comm"))
        if IS_WINDOWS:
            return _program_name(comm).casefold() == _program_name(want).casefold()
        return comm == want
    name = recorded.get("binary") or binary_name
    if not name:
        return False
    if IS_WINDOWS:
        return _program_name(comm).casefold() == str(name).casefold()
    return _program_name(comm) == name


def _wait_gone(proc: subprocess.Popen | None, pid: int, seconds: float) -> bool:
    if proc is not None:
        try:
            proc.wait(max(0.0, seconds))
            return True
        except subprocess.TimeoutExpired:
            return False
    end = time.monotonic() + max(0.0, seconds)
    while True:
        if not pid_alive(pid):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)


def _signal_group(pid: int, sig: int, proc: subprocess.Popen | None) -> bool:
    """POSIX: signal the process group; if that fails, the process itself. False = gone."""
    try:
        os.killpg(pid, sig)  # type: ignore[attr-defined]
        return True
    except ProcessLookupError:
        pass
    except PermissionError:
        pass
    except OSError:
        pass
    try:
        if proc is not None:
            if proc.poll() is not None:
                return False
            proc.send_signal(sig)
        else:
            os.kill(pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        return False
    return True


def _taskkill(pid: int) -> None:
    root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT") or r"C:\Windows"
    taskkill = ntpath.join(root, "System32", "taskkill.exe")
    try:
        subprocess.run(
            [taskkill, "/PID", str(pid), "/T", "/F"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=_TASKKILL_TIMEOUT, check=False, **no_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError):
        log.debug("taskkill for PID %s failed", pid, exc_info=True)


def terminate_tree(
    proc: subprocess.Popen | int, grace: float, kill_wait: float = 2.0, *, ctrl_break: bool = False
) -> bool:
    """Stop a child and everything it started. True if it is gone afterwards.

    POSIX: SIGTERM to the process group (if that fails: to the process), wait `grace`
    seconds, then SIGKILL to the group, wait `kill_wait`.
    Windows: never SIGINT (os.kill(pid, SIGINT) is TerminateProcess there). With
    `ctrl_break=True` and a console shared with the child, CTRL_BREAK_EVENT first
    (only for children started with popen_group_kwargs() in the same console), wait
    `grace`; then `taskkill /PID <pid> /T /F` (the whole tree), then Popen.kill().
    """
    popen = proc if isinstance(proc, subprocess.Popen) else None
    pid = popen.pid if popen is not None else int(proc)  # type: ignore[arg-type]
    if popen is not None and popen.poll() is not None:
        return True
    if popen is None and not pid_alive(pid):
        return True
    if IS_WINDOWS:
        if ctrl_break and has_console():
            try:
                os.kill(pid, getattr(signal, "CTRL_BREAK_EVENT", 1))
                if _wait_gone(popen, pid, grace):
                    return True
            except OSError:
                log.debug("CTRL_BREAK to PID %s failed", pid, exc_info=True)
        _taskkill(pid)
        if _wait_gone(popen, pid, kill_wait):
            return True
        try:
            if popen is not None:
                popen.kill()
            else:
                _winapi().terminate(pid)
        except Exception:  # noqa: BLE001
            log.debug("kill of PID %s failed", pid, exc_info=True)
        return _wait_gone(popen, pid, kill_wait)
    for sig, wait in ((signal.SIGTERM, grace), (getattr(signal, "SIGKILL", signal.SIGTERM), kill_wait)):
        if not _signal_group(pid, sig, popen):
            return _wait_gone(popen, pid, 0.5)
        if _wait_gone(popen, pid, wait):
            return True
    return False


async def terminate_tree_async(proc: asyncio.subprocess.Process, grace: float) -> None:
    """terminate_tree for asyncio processes (the image engine).

    POSIX (as engine.ImageEngine._terminate before 2.0): SIGTERM to the group, wait
    `grace` via proc.wait(), SIGKILL to the group, wait `grace`.
    Windows: `taskkill /T /F` in a thread, wait `grace`, then proc.kill().
    """
    if IS_WINDOWS:
        if proc.returncode is not None:
            return
        await asyncio.to_thread(_taskkill, proc.pid)
        try:
            await asyncio.wait_for(asyncio.shield(proc.wait()), grace)
            return
        except asyncio.TimeoutError:
            pass
        try:
            proc.kill()
        except (ProcessLookupError, OSError):
            pass
        try:
            await asyncio.wait_for(asyncio.shield(proc.wait()), grace)
        except asyncio.TimeoutError:
            log.warning("Process %s survived taskkill and kill()", proc.pid)
        return
    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        if proc.returncode is not None:
            return
        try:
            os.killpg(proc.pid, sig)  # type: ignore[attr-defined]
        except ProcessLookupError:
            pass
        except PermissionError:
            try:
                proc.send_signal(sig)
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(asyncio.shield(proc.wait()), grace)
            return
        except asyncio.TimeoutError:
            continue


def has_console() -> bool:
    """Windows: does this process have a console (CTRL_BREAK can reach children)? POSIX: True."""
    if not IS_WINDOWS:
        return True
    try:
        return bool(_winapi().console_window())
    except Exception:  # noqa: BLE001
        return False


def kill_with_parent(proc: Any) -> None:
    """Windows: put the child into one process-wide Job object with KILL_ON_JOB_CLOSE.

    If the server dies (even hard), Windows closes the job handle and ends every child
    in it: no orphaned llama-server or sd-cli. POSIX: nothing to do (PID files and
    kill_orphan() stay the mechanism). Best effort, never raises.
    """
    if not IS_WINDOWS:
        return
    pid = getattr(proc, "pid", None)
    if not isinstance(pid, int):
        return
    try:
        _winapi().assign_to_kill_job(pid)
    except Exception:  # noqa: BLE001
        log.debug("Could not add PID %s to the job object", pid, exc_info=True)


# ---- Keep awake ----------------------------------------------------------------------
CAFFEINATE = Path("/usr/bin/caffeinate")
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
AWAKE_POLL_SECONDS = 2.0


class AwakeHandle(Protocol):
    def release(self) -> None: ...

    def active(self) -> bool: ...


class _ProcessAwake:
    """Keep-awake helper process (caffeinate, systemd-inhibit): ends with release()."""

    def __init__(self, proc: subprocess.Popen) -> None:
        self.proc = proc

    @property
    def pid(self) -> int:
        return self.proc.pid

    def poll(self) -> int | None:
        return self.proc.poll()

    def release(self) -> None:
        if self.proc.poll() is None:
            terminate_tree(self.proc, grace=2.0, kill_wait=2.0)

    def active(self) -> bool:
        return self.proc.poll() is None


class _ThreadAwake:
    """Windows: a thread holds SetThreadExecutionState until released or until `pid` ends."""

    def __init__(self, pid: int | None, reason: str, poll: float = AWAKE_POLL_SECONDS) -> None:
        self.pid = pid
        self.reason = reason
        self.poll_seconds = poll
        self._stop = threading.Event()
        self._started = threading.Event()
        self._ok = False
        self._thread = threading.Thread(target=self._run, name=f"keep-awake-{reason}", daemon=True)
        self._thread.start()
        self._started.wait(2.0)

    def _run(self) -> None:
        api = _winapi()
        try:
            self._ok = bool(api.set_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
        except Exception:  # noqa: BLE001
            self._ok = False
        self._started.set()
        if not self._ok:
            return
        try:
            while not self._stop.wait(self.poll_seconds):
                if self.pid is not None and not pid_alive(self.pid):
                    break
        finally:
            try:
                api.set_execution_state(ES_CONTINUOUS)
            except Exception:  # noqa: BLE001
                pass
            self._ok = False

    def poll(self) -> int | None:
        return None if self.active() else 0

    def release(self) -> None:
        self._stop.set()
        self._thread.join(timeout=self.poll_seconds + 1.0)

    def active(self) -> bool:
        return self._ok and self._thread.is_alive() and not self._stop.is_set()


def keep_awake_method() -> str | None:
    """"caffeinate" | "windows" | "systemd-inhibit" | None (no way to keep the computer awake)."""
    if IS_MACOS:
        return "caffeinate" if CAFFEINATE.is_file() else None
    if IS_WINDOWS:
        return "windows"
    if IS_LINUX:
        if os.getenv("STUDIO_MODE") in ("offline", "enterprise"):
            return None  # the lock hides the system bus, so systemd-inhibit cannot ask for it
        return "systemd-inhibit" if shutil.which("systemd-inhibit") else None
    return None


def _spawn_awake(argv: list[str]) -> _ProcessAwake | None:
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **popen_group_kwargs(),
        )
    except OSError:
        log.warning("Could not start %s", Path(argv[0]).name)
        return None
    return _ProcessAwake(proc)


def _inhibit_argv(reason: str, waiter: list[str]) -> list[str] | None:
    binary = shutil.which("systemd-inhibit")
    if not binary:
        return None
    return [binary, "--what=sleep:idle", "--who=Cloudfree Studio", f"--why={reason}", "--mode=block", *waiter]


def keep_awake_for_pid(pid: int, reason: str) -> AwakeHandle | None:
    """Keep the computer awake while `pid` runs; ends by itself with the process."""
    method = keep_awake_method()
    if method == "caffeinate":
        return _spawn_awake([str(CAFFEINATE), "-i", "-w", str(int(pid))])
    if method == "windows":
        return _ThreadAwake(int(pid), reason)
    if method == "systemd-inhibit":
        tail = shutil.which("tail") or "tail"
        argv = _inhibit_argv(reason, [tail, f"--pid={int(pid)}", "-f", "/dev/null"])
        return _spawn_awake(argv) if argv else None
    return None


def keep_awake_hold(reason: str) -> AwakeHandle | None:
    """Keep the computer awake until release(); also ends if the server dies."""
    method = keep_awake_method()
    if method == "windows":
        return _ThreadAwake(None, reason)
    # caffeinate and systemd-inhibit wait for the server process: a crash ends them too
    return keep_awake_for_pid(os.getpid(), reason)


# ---- Power, memory, disk ---------------------------------------------------------------
POWER_SUPPLY = Path("/sys/class/power_supply")
PROC_MEMINFO = Path("/proc/meminfo")
PROC_PSI_MEMORY = Path("/proc/pressure/memory")
PSI_FULL_CRITICAL = 10.0
PSI_SOME_RAISED = 20.0
WINDOWS_LOAD_CRITICAL = 95
WINDOWS_LOAD_RAISED = 85


def _empty_power() -> dict[str, Any]:
    return {"source": None, "percent": None, "charging": None, "has_battery": False}


def _empty_memory() -> dict[str, Any]:
    return {"available": None, "total": None, "pressure": None, "swap_used": None}


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def parse_power_supply(root: Path) -> dict[str, Any]:
    """Linux `/sys/class/power_supply/*` -> the dict of operations.read_power().

    Batteries (type Battery, not of a device like a mouse: scope Device) give the charge
    level (mean) and "charging" (status Charging). Mains/USB with online=1 -> on power
    ("netzteil"). A battery and no online supply -> "akku"; without a supply entry the
    battery status decides (Discharging -> "akku"). No battery: has_battery False, "netzteil".
    """
    info = _empty_power()
    try:
        entries = sorted(p for p in Path(root).iterdir() if p.is_dir())
    except OSError:
        return info
    levels: list[int] = []
    statuses: list[str] = []
    supplies = 0
    online = False
    for entry in entries:
        kind = (_read_text(entry / "type") or "").lower()
        if kind == "battery":
            if (_read_text(entry / "scope") or "").lower() == "device":
                continue
            if (_read_text(entry / "present") or "1") == "0":
                continue
            info["has_battery"] = True
            cap = _read_text(entry / "capacity")
            if cap and cap.lstrip("-").isdigit():
                levels.append(max(0, min(100, int(cap))))
            statuses.append((_read_text(entry / "status") or "").lower())
        elif kind in ("mains", "usb", "usb_c", "usb_pd", "usb_type_c"):
            supplies += 1
            if (_read_text(entry / "online") or "0") == "1":
                online = True
    if not info["has_battery"]:
        info["source"] = "netzteil"
        return info
    if levels:
        info["percent"] = round(sum(levels) / len(levels))
    info["charging"] = any(s == "charging" for s in statuses)
    if supplies:
        info["source"] = "netzteil" if online else "akku"
    elif statuses:
        info["source"] = "akku" if all(s == "discharging" for s in statuses) else "netzteil"
    return info


def parse_meminfo(text: str) -> dict[str, Any]:
    """`/proc/meminfo` -> available, total, swap_used in bytes (pressure: see parse_psi)."""
    values: dict[str, int] = {}
    for line in (text or "").splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if not parts:
            continue
        try:
            number = int(parts[0])
        except ValueError:
            continue
        unit = parts[1].lower() if len(parts) > 1 else ""
        values[key.strip()] = number * 1024 if unit == "kb" else number
    out = _empty_memory()
    out["available"] = values.get("MemAvailable")
    out["total"] = values.get("MemTotal")
    if "SwapTotal" in values and "SwapFree" in values:
        out["swap_used"] = max(0, values["SwapTotal"] - values["SwapFree"])
    return out


def parse_psi(text: str) -> str | None:
    """`/proc/pressure/memory` -> "normal" | "erhoeht" | "kritisch" (None if unreadable).

    full avg10 >= 10 % -> critical (all tasks stalled on memory); some avg10 >= 20 % -> raised.
    """
    some = full = None
    for line in (text or "").splitlines():
        parts = line.split()
        if not parts:
            continue
        for field in parts[1:]:
            name, _, value = field.partition("=")
            if name != "avg10":
                continue
            try:
                number = float(value)
            except ValueError:
                continue
            if parts[0] == "some":
                some = number
            elif parts[0] == "full":
                full = number
    if some is None and full is None:
        return None
    if full is not None and full >= PSI_FULL_CRITICAL:
        return "kritisch"
    if some is not None and some >= PSI_SOME_RAISED:
        return "erhoeht"
    return "normal"


def windows_power(ac_line: int, battery_flag: int, percent: int) -> dict[str, Any]:
    """SYSTEM_POWER_STATUS -> the dict of operations.read_power().

    BatteryFlag 128 = no battery, 255 = unknown; ACLineStatus 1 = on power, 0 = battery,
    255 = unknown; flag & 8 = charging; BatteryLifePercent 255 = unknown.
    """
    info = _empty_power()
    source = {1: "netzteil", 0: "akku"}.get(int(ac_line))
    if battery_flag == 128 or battery_flag == 255:
        # Desktop PC (or unknown): no battery rule
        info["source"] = source or "netzteil"
        return info
    info["has_battery"] = True
    info["source"] = source
    info["charging"] = bool(battery_flag & 8)
    info["percent"] = None if percent == 255 else max(0, min(100, int(percent)))
    return info


def windows_memory(load: int, avail: int, total: int, page_total: int, page_avail: int) -> dict[str, Any]:
    """MEMORYSTATUSEX -> the dict of operations.read_memory().

    Pressure from dwMemoryLoad (95 % -> critical, 85 % -> raised); swap used = commit
    charge beyond physical memory (page file total/available include RAM on Windows).
    """
    if load >= WINDOWS_LOAD_CRITICAL:
        pressure = "kritisch"
    elif load >= WINDOWS_LOAD_RAISED:
        pressure = "erhoeht"
    else:
        pressure = "normal"
    return {
        "available": int(avail),
        "total": int(total),
        "pressure": pressure,
        "swap_used": max(0, (int(page_total) - int(page_avail)) - (int(total) - int(avail))),
    }


def read_power() -> dict[str, Any]:
    """Power source and battery like operations.read_power() (macOS: pmset, as before)."""
    try:
        if IS_MACOS:
            from .operations import parse_pmset, _run, PMSET

            return parse_pmset(_run([str(PMSET), "-g", "batt"]))
        if IS_LINUX:
            return parse_power_supply(POWER_SUPPLY)
        if IS_WINDOWS:
            status = _winapi().power_status()
            if status is None:
                return _empty_power()
            return windows_power(*status)
    except Exception:  # noqa: BLE001
        log.debug("Power state not readable", exc_info=True)
    return _empty_power()


def read_memory() -> dict[str, Any]:
    """Free memory, total, pressure and swap like operations.read_memory()."""
    try:
        if IS_MACOS:
            from .operations import read_memory as _mac_memory

            return _mac_memory()
        if IS_LINUX:
            info = parse_meminfo(_read_text(PROC_MEMINFO) or "")
            psi = _read_text(PROC_PSI_MEMORY)
            info["pressure"] = parse_psi(psi) if psi else None
            return info
        if IS_WINDOWS:
            status = _winapi().memory_status()
            if status is None:
                return _empty_memory()
            return windows_memory(*status)
    except Exception:  # noqa: BLE001
        log.debug("Memory state not readable", exc_info=True)
    return _empty_memory()


def disk_free(path: Path) -> int | None:
    """Free bytes on the volume of `path` (the nearest existing parent); None if unreadable."""
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        free = int(shutil.disk_usage(p).free)
        from . import enterprise
        if IS_MACOS and enterprise.managed():
            # The encrypted volume reports the size it may grow to, not what the Mac still has room for.
            free = min(free, int(shutil.disk_usage(Path.home()).free))
        return free
    except OSError:
        return None


def mount_point(path: Path) -> Path:
    """The folder a drive is mounted on that holds `path` (the drive letter on Windows)."""
    p = Path(path).resolve()
    while not os.path.ismount(p) and p != p.parent:
        p = p.parent
    return p


def unmounted(path: Path) -> bool:
    """macOS: `path` is below /Volumes/<name>, but no drive is mounted there.

    A leftover folder in /Volumes looks like the drive and lies on the internal disk. Other
    systems have no fixed place for drives: always False.
    """
    parts = Path(path).parts
    if not IS_MACOS or len(parts) < 3 or parts[1] != "Volumes":
        return False
    volume = Path(*parts[:3])
    return not volume.is_symlink() and not os.path.ismount(volume)


def _mac_mounts() -> dict[str, tuple[str, ...]]:
    """macOS: what is mounted where, with its options ("apfs", "local", "nobrowse" …)."""
    out = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=5, check=False).stdout
    lines = [line.partition(" on ")[2].rpartition(" (") for line in out.splitlines()]
    return {place: tuple(word.strip() for word in options.rstrip(")").split(",")) for place, _, options in lines if place}


def _hidden_mounts() -> set[str]:
    """macOS: volumes the Finder does not show (Recovery, the encrypted workspace)."""
    return {place for place, options in _mac_mounts().items() if "nobrowse" in options}


def _linux_mounts() -> dict[str, tuple[str, str]]:
    """Linux: what is mounted where: (kind of file system, device). The last mount on a folder counts."""
    found = {}
    for line in Path("/proc/self/mountinfo").read_text("utf-8", "surrogateescape").splitlines():
        head, _, tail = line.partition(" - ")
        place, kind = head.split(" ")[4], tail.split(" ")
        if len(kind) > 1:
            found[re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), place)] = kind[0], kind[1]
    return found


def external_drives() -> list[Path]:
    """Mounted drives besides the one the system runs from: for a backup, and for sharing a folder on them."""
    found: list[Path] = []
    try:
        if IS_MACOS:
            # The system volume is a link here ("Macintosh HD" -> /) and is left out
            hidden = _hidden_mounts()
            found = [p for p in Path("/Volumes").iterdir()
                     if not p.is_symlink() and not p.name.startswith(".") and str(p) not in hidden]
        elif IS_LINUX:
            for base in _linux_places():
                found += [base, *(base.iterdir() if base.is_dir() else [])]
        elif IS_WINDOWS:
            system = os.environ.get("SystemDrive", "C:").upper()
            return [Path(f"{c}:\\") for c in "DEFGHIJKLMNOPQRSTUVWXYZABC" if f"{c}:" != system and os.path.isdir(f"{c}:\\")]
        return sorted((p for p in found if os.path.ismount(p)), key=lambda p: p.name.casefold())
    except (OSError, subprocess.SubprocessError):
        log.debug("Drives not readable", exc_info=True)
        return []


def _linux_places() -> tuple[Path, ...]:
    """Where Linux mounts drives, the more exact folders first."""
    user = Path.home().name
    return Path("/run/media") / user, Path("/media") / user, Path("/media"), Path("/mnt")


def drive_place(path: Path | str) -> Path | None:
    """Where the drive that holds `path` would be mounted, also while it is not connected. None: no place for drives."""
    path = Path(path)
    if IS_WINDOWS:
        letter = ntpath.splitdrive(str(path))[0].upper()
        system = os.environ.get("SystemDrive", "C:").upper()
        return Path(letter + "\\") if re.fullmatch("[A-Z]:", letter) and letter != system else None
    for base in (Path("/Volumes"),) if IS_MACOS else _linux_places():
        if base in path.parents and path not in _linux_places():
            return base / path.parts[len(base.parts)]
    return None


# On Linux everything a program serves ("fuse.…") may come from another computer, except these
_FUSE_HERE = {"fuse.exfat", "fuse.ntfs", "fuse.ntfs-3g", "fuse.gocryptfs", "fuse.encfs", "fuse.cryfs", "fuse.veracrypt", "fuse.bindfs",
              "fuse.mergerfs", "fuse.apfs", "fuse.dislocker"}
_FAR = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "ncpfs", "afs", "ceph", "9p", "virtiofs", "davfs", "davfs2", "coda", "lustre", "gfs2", "ocfs2",
        "glusterfs", "beegfs", "vboxsf"}
DRIVE_REMOTE = 4


class Drive(NamedTuple):
    path: Path
    name: str  # as the person sees it: "Archive", on Windows "Archive (E:)"
    id: str | None  # of its file system, to know it again. None: this system does not say
    network: bool  # its files lie on another computer (or nobody can say)


def drives() -> list[Drive]:
    """The connected drives besides the one of the system, with what Studio has to know before it shares a folder there.

    Only the lists of the system are read here: a network drive that does not answer would hold up whoever touches it."""
    found = []
    try:
        if IS_WINDOWS:
            api, system = _winapi(), os.environ.get("SystemDrive", "C:").upper()
            for letter in (f"{c}:" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
                root = letter + "\\"
                kind = api.drive_type(root) if letter != system else 0
                if kind == DRIVE_REMOTE:
                    found.append(Drive(Path(root), letter, None, True))
                elif kind > 1 and os.path.isdir(root):  # 0, 1: no such drive. No folder: an empty reader for cards or discs
                    label, uid = api.volume(root)
                    found.append(Drive(Path(root), f"{label} ({letter})" if label else letter, uid, False))
        elif IS_MACOS:
            for place, options in _mac_mounts().items():
                path = Path(place)
                if path.parent == Path("/Volumes") and not path.name.startswith(".") and "nobrowse" not in options:
                    here = "local" in options
                    found.append(Drive(path, path.name, _mac_volume_id(path) if here else None, not here))
        elif IS_LINUX:
            ids, places = _linux_ids(), _linux_places()
            for place, (kind, device) in _linux_mounts().items():
                path = Path(place)
                if (path in places or path.parent in places) and kind != "autofs":
                    far = kind in _FAR or kind.startswith("fuse.") and kind not in _FUSE_HERE
                    found.append(Drive(path, path.name, None if far else _linux_id(ids, device), far))
    except Exception:  # noqa: BLE001 - without the list there are no drives to share
        log.debug("Drives not readable", exc_info=True)
    return found if IS_WINDOWS else sorted(found, key=lambda drive: drive.name.casefold())


def _linux_id(ids: dict[int, str], device: str) -> str | None:
    try:
        return ids.get(os.stat(device).st_rdev) if device.startswith("/dev/") else None
    except OSError:
        return None


def _linux_ids() -> dict[int, str]:
    try:
        return {link.stat().st_rdev: link.name for link in Path("/dev/disk/by-uuid").iterdir()}
    except OSError:
        return {}


def _mac_volume_id(path: Path) -> str | None:
    """The UUID of a volume (getattrlist, ATTR_VOL_UUID)."""
    import ctypes
    import uuid

    class Wanted(ctypes.Structure):
        _fields_ = [("count", ctypes.c_uint16), ("reserved", ctypes.c_uint16), ("common", ctypes.c_uint32), ("volume", ctypes.c_uint32),
                    ("folder", ctypes.c_uint32), ("file", ctypes.c_uint32), ("fork", ctypes.c_uint32)]

    wanted, answer = Wanted(count=5, volume=0x80000000 | 0x00040000), ctypes.create_string_buffer(64)
    call = ctypes.CDLL(None, use_errno=True).getattrlist
    call.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong]
    # without an id Studio goes by the place alone
    if call(os.fsencode(path), ctypes.byref(wanted), answer, len(answer), 0) or int.from_bytes(answer.raw[:4], sys.byteorder) < 20:
        return None
    return str(uuid.UUID(bytes=answer.raw[4:20])).upper() if any(answer.raw[4:20]) else None


# ---- Trash ---------------------------------------------------------------------------
# Windows: only items up to this size go to the Recycle Bin. A larger item than the bin
# holds (or a drive without a bin, or "delete immediately" in its settings) would be
# deleted for good by SHFileOperation without asking; those go to "<parent>\.trash".
RECYCLE_MAX_BYTES = 1 * GiB
DRIVE_FIXED = 3


def _unique(directory: Path, name: str) -> Path:
    target = directory / name
    if not target.exists() and not target.is_symlink():
        return target
    stamp = time.strftime("%Y-%m-%d %H.%M.%S")
    stem, dot, ext = name.partition(".")
    for i in range(1, 1000):
        candidate = directory / (f"{stem} {stamp}" + (f" {i}" if i > 1 else "") + (dot + ext if dot else ""))
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise FileExistsError(errno.EEXIST, "no free name in the Trash", str(directory / name))


def trash_dir_for(path: Path) -> Path | None:
    """The Trash folder for `path`: STUDIO_TRASH_DIR, else the system's (per volume on macOS).

    Windows without STUDIO_TRASH_DIR: None = the system Recycle Bin (no folder path).
    """
    explicit = os.environ.get("STUDIO_TRASH_DIR")
    if explicit:
        return Path(explicit).expanduser()
    if IS_WINDOWS:
        return None
    home = Path.home()
    if IS_MACOS:
        home_trash = home / ".Trash"
        try:
            if path.stat().st_dev == home.stat().st_dev:
                return home_trash
        except OSError:
            return home_trash
        # Another volume: its own .Trashes/<uid>
        mount = path.resolve()
        while mount.parent != mount and mount.parent.stat().st_dev == path.stat().st_dev:
            mount = mount.parent
        return mount / ".Trashes" / str(os.getuid())  # type: ignore[attr-defined]
    if IS_LINUX:
        data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
        return data / "Trash"
    return path.parent / ".trash"


def clone_file(source: Path, target: Path) -> bool:
    """macOS on APFS: a copy that shares the blocks of the original and needs no space.

    False where that is not possible (another volume, no APFS); the caller then copies the bytes.
    Not `cp -c`: it falls back to a full copy without a word.
    """
    if not IS_MACOS:
        return False
    import ctypes

    try:
        clone = ctypes.CDLL(None).clonefile
    except (AttributeError, TypeError):  # tests that only pretend to run on a Mac
        return False
    clone.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    return clone(os.fsencode(source), os.fsencode(target), 0) == 0


def change_time(path: Path) -> int | None:
    """When the file was last changed in any way. Setting the modification time back changes it too.

    None if the system does not say. Windows: `st_ctime` is the time of creation there, so ask NTFS.
    """
    if IS_WINDOWS:
        return _winapi().change_time(str(path))
    return path.stat().st_ctime_ns


def supervisor_dir() -> Path:
    """The folder of scripts/studio_modes.py (`ROOT`): outside the Studio folder, private to the person.

    A server that is locked in Offline can write to the Studio folder, but not here.
    """
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(base) / "Cloudfree Studio Enterprise"
    if IS_MACOS:
        return Path.home() / "Library/Application Support/Cloudfree Studio Enterprise"
    import pwd  # HOME can differ between a terminal and the menu of the desktop

    return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/share/cloudfree-studio-enterprise"


def read_past_cache(stream: Any) -> None:
    """macOS: reading this file does not fill the file cache (large models before a render)."""
    if not IS_MACOS:
        return
    # ImportError, AttributeError: tests that only pretend to run on a Mac
    with contextlib.suppress(OSError, ImportError, AttributeError):
        import fcntl

        fcntl.fcntl(stream, fcntl.F_NOCACHE, 1)


def _tree_size(path: Path, limit: int) -> int:
    """Size of a file or folder; stops counting above `limit`."""
    try:
        if path.is_file() or path.is_symlink():
            return path.lstat().st_size
    except OSError:
        return limit + 1
    total = 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
            if total > limit:
                return total
    return total


def _trash_beside(path: Path) -> Path:
    """Into the folder ".trash" next to the item, never a copy. A link with that name could lead anywhere, so it is refused."""
    folder = path.parent / ".trash"
    folder.mkdir(exist_ok=True)
    if folder.is_symlink() or folder.is_junction():
        raise OSError(errno.ELOOP, "the folder .trash there is a link", str(folder))
    target = _unique(folder, path.name)
    if os.rename in os.supports_dir_fd:
        inside = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.rename(path, target.name, dst_dir_fd=inside)
        finally:
            os.close(inside)
    else:
        rename(path, target)
    return target


def _private_folder(folder: Path) -> None:
    """A Trash that Studio has to create is only for this account: what lies in it left the folder that protected it."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    folder.mkdir(mode=0o700, exist_ok=True)


def _windows_trash(path: Path) -> Path | None:
    absolute = Path(os.path.abspath(path))
    size = _tree_size(absolute, RECYCLE_MAX_BYTES)
    use_bin = len(str(absolute)) < 260 and size <= RECYCLE_MAX_BYTES
    api = _winapi()
    if use_bin:
        try:
            use_bin = api.drive_type(str(absolute)) == DRIVE_FIXED and not api.recycle_bin_disabled(str(absolute))
        except Exception:  # noqa: BLE001
            use_bin = False
    if use_bin:
        # An item bigger than the configured bin size is deleted for good by the shell
        # without asking: such items go to the .trash folder instead.
        try:
            capacity = api.recycle_capacity(str(absolute)) if hasattr(api, "recycle_capacity") else None
        except Exception:  # noqa: BLE001
            capacity = None
        if capacity is not None and size > capacity:
            use_bin = False
    if use_bin:
        try:
            ok = api.recycle(str(absolute))
        except Exception:  # noqa: BLE001
            log.debug("Recycle Bin failed for %s", absolute, exc_info=True)
            ok = False
        if ok and not absolute.exists():
            log.info("Moved to the Recycle Bin: %s", absolute)
            return None
    target = _trash_beside(absolute)
    log.info("Moved to the Trash: %s -> %s", absolute, target)
    return target


# A virus scanner reads a program right after it was written; until it is done, Windows refuses
# to rename the folder the program is in ("Access is denied").
RENAME_PATIENCE = 15.0


def rename(src: Path, dst: Path) -> None:
    """os.replace; on Windows tried again for up to RENAME_PATIENCE seconds on PermissionError."""
    end = time.monotonic() + RENAME_PATIENCE
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not IS_WINDOWS or time.monotonic() >= end:
                raise
            time.sleep(0.1)


def move_to_trash(path: Path) -> Path | None:
    """Move a file or folder to the Trash (restorable). Never deletes.

    Returns the new path, or None when the item went to the Windows Recycle Bin.
    Raises FileNotFoundError if `path` is missing, OSError if it cannot be moved.
    """
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        raise FileNotFoundError(path)
    if IS_WINDOWS and not os.environ.get("STUDIO_TRASH_DIR"):
        return _windows_trash(path)
    trash = trash_dir_for(path)
    assert trash is not None
    freedesktop = not os.environ.get("STUDIO_TRASH_DIR") and IS_LINUX
    files_dir = trash / "files" if freedesktop else trash
    _private_folder(trash)
    _private_folder(files_dir)
    target = _unique(files_dir, path.name)
    note = trash / "info" / f"{target.name}.trashinfo"
    if freedesktop:
        _private_folder(note.parent)
        with open(note, "w", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)) as f:
            f.write("[Trash Info]\n"
                    f"Path={quote(str(path.resolve()))}\n"
                    f"DeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
    try:
        rename(path, target)
    except OSError as exc:
        if freedesktop:
            note.unlink(missing_ok=True)
        if exc.errno != errno.EXDEV:
            raise
        target = _trash_beside(path)  # different drive and no Trash there
    log.info("Moved to the Trash: %s -> %s", path, target)
    return target


# ---- A new version of a file ---------------------------------------------------------------
_ACL = "system.posix_acl_access"
_NO_LISTS = {errno.ENOTSUP, errno.EOPNOTSUPP}  # a drive without access lists


def same_list(one: int, other: int) -> bool:
    """macOS and Linux: do two files have the same access list, or both none?"""
    try:
        return _access_list(one) == _access_list(other)
    except OSError:
        return False


def handed_on_alike(old: int, new: int) -> bool:
    """macOS and Linux: does the folder of `new`, a file just made, still hand on what the file `old` has from it?
    Linux does not note where an entry comes from: there a list from the folder has to be the one of `old`."""
    try:
        one, other = _access_list(old), _access_list(new)
        if hasattr(os, "getxattr"):
            return not other or one == other
        # "user:<id>:<name>:<number>:allow,inherited:read"
        one, other = ([entry for entry in entries if b"inherited" in entry.split(b":")[-2].split(b",")] for entries in (one, other))
        return one == other
    except OSError:
        return False


def _access_list(fd: int) -> list[bytes]:
    """The entries for named accounts and groups. The order counts on a Mac: the first one that fits decides."""
    if hasattr(os, "getxattr"):
        try:
            raw = os.getxattr(fd, _ACL)
        except OSError as exc:
            if exc.errno in _NO_LISTS | {errno.ENODATA}:
                return []
            raise
        # a version, then entries of 8 bytes: kind, rights, account. 2 is a named account, 8 a named group, 4 the group of the file
        entries = [raw[at:at + 8] for at in range(4, len(raw), 8)]
        return sorted(one for one in entries if int.from_bytes(one[:2], "little") in (2, 4, 8))
    lib = _mac_lists()
    if lib is None:
        return []
    import ctypes

    found = _mac_list(lib, fd)
    if not found:
        return []
    try:
        text = lib.acl_to_text(found, None)
        if not text:
            raise OSError(ctypes.get_errno(), "acl_to_text")
        try:
            return [line for line in ctypes.string_at(text).splitlines()[1:] if line]
        finally:
            lib.acl_free(text)
    finally:
        lib.acl_free(found)


def _take_list(old: int, new: int) -> bool:
    """`new` gets the access list of `old` as it is, also if that is none and the folder hands one on. False: not possible.
    On Linux nobody gets in through it before `os.fchmod` says how much its entries and all others may do at most."""
    try:
        if _access_list(old) == _access_list(new):
            return True
        if not _access_list(old):
            return _drop_list(new)
        if hasattr(os, "getxattr"):
            raw = bytearray(os.getxattr(old, _ACL))
            for at in range(4, len(raw), 8):
                if raw[at] in (16, 32):  # the most any entry gives, and all others
                    raw[at + 2] = 0
            os.setxattr(new, _ACL, bytes(raw))
        elif lib := _mac_lists():
            found = _mac_list(lib, old)
            try:
                if lib.acl_set_fd_np(new, found, _MAC_LIST):
                    return False
            finally:
                lib.acl_free(found)
        return _access_list(old) == _access_list(new)
    except OSError:
        return False


def _drop_list(fd: int) -> bool:
    """No access list any more. An error if there is still one afterwards: then more people could read the file than may."""
    if not _access_list(fd):
        return True
    if hasattr(os, "getxattr"):
        os.removexattr(fd, _ACL)
    elif lib := _mac_lists():
        import ctypes

        note = lib.filesec_init()
        if note:
            try:
                # FILESEC_ACL and _FILESEC_REMOVE_ACL of sys/fcntl.h: the way of `chmod -N`
                if not lib.filesec_set_property(note, 5, ctypes.c_void_p(1)):
                    lib.fchmodx_np(fd, note)
            finally:
                lib.filesec_free(note)
    if _access_list(fd):
        raise PermissionError(errno.EACCES, "The access list of a file could not be removed")
    return True


_MAC_LIST = 0x100  # ACL_TYPE_EXTENDED


def _mac_lists() -> Any:
    """The functions of macOS for access lists, None: tests that only pretend to run on a Mac."""
    if not IS_MACOS:
        return None
    import ctypes

    number, pointer = ctypes.c_int, ctypes.c_void_p
    try:
        lib = ctypes.CDLL(None, use_errno=True)
        for name, takes, gives in (
            ("acl_get_fd_np", [number, number], pointer), ("acl_set_fd_np", [number, pointer, number], number),
            ("acl_to_text", [pointer, pointer], pointer), ("acl_free", [pointer], number),
            ("filesec_init", [], pointer), ("filesec_free", [pointer], None),
            ("filesec_set_property", [pointer, number, pointer], number), ("fchmodx_np", [number, pointer], number),
        ):
            function = getattr(lib, name)
            function.argtypes, function.restype = takes, gives
    except (AttributeError, TypeError):
        return None
    return lib


def _mac_list(lib: Any, fd: int) -> int | None:
    import ctypes

    found = lib.acl_get_fd_np(fd, _MAC_LIST)
    if not found and (code := ctypes.get_errno()) not in _NO_LISTS | {errno.ENOENT}:
        raise OSError(code, os.strerror(code))
    return found


def without_group(fd: int) -> int:
    """The rights of a file for another group: everybody gets only what its group and all others may do. A group can also
    have fewer rights than all others, and then its members are kept out."""
    mode = os.fstat(fd).st_mode
    both = mode & mode >> 3 & 0o007
    if hasattr(os, "getxattr"):  # with an access list the mode shows the most any entry gives, not what the group may do
        for entry in _access_list(fd):
            if entry[0] == 4:
                both &= entry[2]
    return mode & 0o700 | both << 3 | both


def open_from_birth(fd: int) -> bool:
    """macOS: does a file that was just made for its owner alone have a list from its folder all the same? Whoever that lets
    in may have opened it already, and keeps it open. Linux: the rights it was made with limit such a list too."""
    try:
        return IS_MACOS and bool(_access_list(fd))
    except OSError:  # a drive that cannot say
        return False


def take_list(old: int, new: int) -> None:
    """macOS and Linux: `new` gets the access list of `old`, or an error."""
    if not _take_list(old, new):
        raise PermissionError(errno.EACCES, "The access list of a file could not be kept")


def close_to_others(fd: int) -> None:
    """macOS and Linux: only the person can read this file or open this folder from now on, whatever its folder hands on."""
    os.fchmod(fd, os.fstat(fd).st_mode & 0o700)
    _drop_list(fd)


def keep_traits(old: int, new: int, *, back: bool = False, now: int | None = None) -> None:
    """macOS and Linux: the new version of a file (`new`, open for writing) takes over what belongs to the old one besides
    its text: rights, group, access list, extended attributes (tags of Finder, the mark of a download), and on a Mac
    also "hidden" and the date of creation. The date of change is the new one. `back`: `old` is an earlier state that comes
    back, and `now` what has its name at the moment. That can be another file, or the person has shut somebody out since
    then, there or for the whole folder. If the lists differ, only the person gets any rights: a list can also keep
    somebody out. Nobody gets in who could not read both."""
    st = os.fstat(old)
    # Without the marks that let a program run with the rights of its file: they were given to the old text
    mode = st.st_mode & 0o777
    if IS_MACOS:
        _mac_traits(old, new, st)
    elif hasattr(os, "listxattr"):
        names: list[str] = []
        with contextlib.suppress(OSError):  # a drive without them
            names = os.listxattr(old)
        for name in names:
            if name == _ACL:
                continue
            try:
                os.setxattr(new, name, os.getxattr(old, name))
            except OSError as exc:  # "security." and "trusted." belong to the system
                if name.startswith("user."):
                    log.warning("An extended attribute of a file could not be kept: %s", exc.strerror)
    access = not back or (handed_on_alike(old, new) if now is None else same_list(old, now))
    group = now is None or os.fstat(now).st_gid == st.st_gid
    if group and st.st_gid != os.fstat(new).st_gid:  # before the list, which has a place for the group as well
        try:
            os.fchown(new, -1, st.st_gid)
        except OSError:  # not a member of that group
            group = False
    if not access or not _take_list(old, new):
        close_to_others(new)
        mode &= 0o700
    elif not group:
        mode = without_group(old)
    if now is not None:
        current = os.fstat(now).st_mode
        mode = mode & (current if group else without_group(now)) & 0o077 | (mode | current) & 0o700
    os.fchmod(new, mode)  # last and only once: until now nobody else could open the new file


def traits_size(fd: int) -> int:
    """macOS and Linux: how many bytes the extended attributes of a file have, with the resource fork of a Mac."""
    if hasattr(os, "listxattr"):
        try:
            return sum(len(os.getxattr(fd, name)) for name in os.listxattr(fd))
        except OSError:  # a drive without them
            return 0
    if not IS_MACOS:
        return 0
    import ctypes

    lib = ctypes.CDLL(None, use_errno=True)
    names_of, size_of = lib.flistxattr, lib.fgetxattr
    names_of.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int]
    size_of.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
    names_of.restype = size_of.restype = ctypes.c_ssize_t
    names = ctypes.create_string_buffer(max(names_of(fd, None, 0, 0), 0) + 1)
    length = names_of(fd, names, len(names), 0)
    if length < 0:
        return 0
    return sum(max(size_of(fd, name, None, 0, 0, 0), 0) for name in names.raw[:length].split(b"\0") if name)


def _mac_traits(old: int, new: int, st: os.stat_result) -> None:
    import ctypes

    class AttrList(ctypes.Structure):
        _fields_ = [("bitmapcount", ctypes.c_uint16), ("reserved", ctypes.c_uint16)] + [
            (name, ctypes.c_uint32) for name in ("commonattr", "volattr", "dirattr", "fileattr", "forkattr")]

    class TimeSpec(ctypes.Structure):
        _fields_ = [("tv_sec", ctypes.c_long), ("tv_nsec", ctypes.c_long)]

    try:
        lib = ctypes.CDLL(None, use_errno=True)
        copy, set_attributes, set_flags = lib.fcopyfile, lib.fsetattrlist, lib.fchflags
    except (AttributeError, TypeError):  # tests that only pretend to run on a Mac
        return
    copy.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    set_attributes.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32]
    set_flags.argtypes = [ctypes.c_int, ctypes.c_uint32]
    attributes, date_of_creation, hidden = 1 << 2, 0x200, 0x8000
    seconds = int(st.st_birthtime)  # type: ignore[attr-defined]
    created = TimeSpec(seconds, int((st.st_birthtime - seconds) * 1e9))  # type: ignore[attr-defined]
    results = [
        copy(old, new, None, attributes),
        set_attributes(new, ctypes.byref(AttrList(5, 0, date_of_creation)), ctypes.byref(created), ctypes.sizeof(created), 0),
        # no other flag: a locked file could not be moved into its place any more
        set_flags(new, hidden) if st.st_flags & hidden else 0,  # type: ignore[attr-defined]
    ]
    if any(results):
        log.warning("Not everything that belongs to a file could be kept: %s", results)


def replace_text(path: Path, new: Path) -> None:
    """Windows: the file `new` becomes the content of `path`, which keeps its date of creation, its rights and attributes and
    its alternate streams (such as the mark of a download). On an error `path` stays as it was."""
    api = _winapi()
    for _ in range(5):
        if not api.replace_file(str(path), str(new)):
            return
        time.sleep(0.05)  # a virus scanner or another program has it open
    if path.exists():
        # a drive that cannot do this (FAT, some network drives): there is nothing to lose but the date
        if api.has_streams(str(path)):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
        shutil.copystat(path, new)
        os.utime(new)
    os.replace(new, path)


# ---- Single instance, sockets, shutdown, console ----------------------------------------
class AlreadyRunning(Exception):
    """Another Studio holds the lock of this data folder. str(exc) = its PID ("" if unknown)."""


WINDOWS_LOCK_OFFSET = 1 << 20


def lock_instance(lock_file: Path) -> int:
    """Exclusive lock per STUDIO_HOME, held for the process lifetime; returns the fd.

    POSIX: flock on the file, our PID written at offset 0. Windows: msvcrt lock on one
    byte at 1 MiB (so the PID at offset 0 stays readable for the second instance).
    The lock goes away with the process (also on kill -9 / TerminateProcess). It needs no
    free space once the file exists: on a full drive only the PID is missing.
    """
    path = Path(lock_file)
    create_private_folder(path.parent)
    if IS_WINDOWS:
        return _lock_windows(path)
    import fcntl

    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            other = os.pread(fd, 32, 0).decode("ascii", "replace").strip()
        except OSError:
            other = ""
        os.close(fd)
        raise AlreadyRunning(other) from None
    try:
        os.ftruncate(fd, 0)
        os.pwrite(fd, f"{os.getpid()}\n".encode("ascii"), 0)
    except OSError as exc:
        log.warning("Could not write the PID into the lock file: %s", exc)
    return fd


def _lock_windows(path: Path) -> int:
    import msvcrt

    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    try:
        os.lseek(fd, WINDOWS_LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
    except OSError:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            other = os.read(fd, 32).decode("ascii", "replace").strip()
        except OSError:
            other = ""
        os.close(fd)
        raise AlreadyRunning(other) from None
    try:
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, f"{os.getpid()}\n".encode("ascii"))
    except OSError as exc:
        log.warning("Could not write the PID into the lock file: %s", exc)
    return fd


def configure_listen_socket(sock: socket.socket) -> None:
    """POSIX: SO_REUSEADDR (restart right after a stop). Windows: SO_EXCLUSIVEADDRUSE.

    On Windows SO_REUSEADDR would let a second server bind the very same port.
    """
    if IS_WINDOWS:
        option = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if option is not None:
            sock.setsockopt(socket.SOL_SOCKET, option, 1)
        return
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)


SHUTDOWN_TOKEN_ENV = "STUDIO_SHUTDOWN_TOKEN"
SHUTDOWN_TOKEN_MIN = 32
_shutdown_handler: Callable[[], None] | None = None


def take_shutdown_token() -> str | None:
    """The desktop shell's shutdown token, removed from the environment (children never see it).

    None unless it has at least 32 characters.
    """
    token = os.environ.pop(SHUTDOWN_TOKEN_ENV, None)
    if not token:
        return None
    token = token.strip()
    return token if len(token) >= SHUTDOWN_TOKEN_MIN else None


def set_shutdown_handler(fn: Callable[[], None] | None) -> None:
    global _shutdown_handler
    _shutdown_handler = fn


def request_shutdown() -> bool:
    """Ask the running server to stop gracefully (lifespan stop runs). False if no handler."""
    handler = _shutdown_handler
    if handler is None:
        return False
    try:
        handler()
    except Exception:  # noqa: BLE001
        log.exception("Shutdown handler failed")
        return False
    return True


def ensure_utf8_stdio() -> None:
    """Windows: console output in UTF-8 (German texts, paths). Elsewhere nothing."""
    if not IS_WINDOWS:
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


# ---- Process memory (memory_usage.py) ------------------------------------------------------
def process_private_bytes(pid: int) -> int | None:
    """Windows: PrivateUsage of a process (GetProcessMemoryInfo). None elsewhere or unknown."""
    if not IS_WINDOWS:
        return None
    try:
        return _winapi().private_bytes(pid)
    except Exception:  # noqa: BLE001
        return None


def limit_self(seconds: int, memory: int) -> bool:
    """For a process that reads a file from outside: at most `seconds` of computing and `memory` bytes. What asks for
    more gets a MemoryError. False: no limit for the memory. macOS has none a process can count on, so the parent has
    to look (`memory_usage.held`)."""
    try:
        if IS_WINDOWS:
            return bool(_winapi().limit_memory(memory))
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds + 5))
        if IS_LINUX:
            resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        return IS_LINUX
    except Exception:  # noqa: BLE001
        log.debug("Could not limit this process", exc_info=True)
        return False


# ---- Windows API (ctypes), the one seam for tests ------------------------------------------
class _WinApi:
    """Thin ctypes layer. Created only on Windows; tests replace `_winapi` with a fake."""

    PROCESS_TERMINATE = 0x0001
    PROCESS_SET_QUOTA = 0x0100
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    ERROR_ACCESS_DENIED = 5
    JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x0100
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes
        self.wintypes = wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        self.k32 = k
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD)]
        k.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.GetConsoleWindow.restype = wintypes.HWND
        k.SetThreadExecutionState.restype = wintypes.DWORD
        k.SetThreadExecutionState.argtypes = [wintypes.DWORD]
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        k.GetDriveTypeW.restype = wintypes.UINT
        self._job: Any = None
        self._job_lock = threading.Lock()

    # processes
    def _open(self, pid: int, access: int) -> Any:
        return self.k32.OpenProcess(access, False, int(pid))

    def pid_alive(self, pid: int) -> bool:
        h = self._open(pid, self.PROCESS_QUERY_LIMITED_INFORMATION)
        if not h:
            # Access denied = it exists (another user's process)
            return self.ctypes.get_last_error() == self.ERROR_ACCESS_DENIED
        try:
            code = self.wintypes.DWORD()
            if not self.k32.GetExitCodeProcess(h, self.ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            self.k32.CloseHandle(h)

    def process_start(self, pid: int) -> str:
        h = self._open(pid, self.PROCESS_QUERY_LIMITED_INFORMATION)
        if not h:
            return ""
        try:
            ft = [self.wintypes.FILETIME() for _ in range(4)]
            if not self.k32.GetProcessTimes(h, *(self.ctypes.byref(f) for f in ft)):
                return ""
            return str((ft[0].dwHighDateTime << 32) | ft[0].dwLowDateTime)
        finally:
            self.k32.CloseHandle(h)

    def process_image(self, pid: int) -> str:
        h = self._open(pid, self.PROCESS_QUERY_LIMITED_INFORMATION)
        if not h:
            return ""
        try:
            size = self.wintypes.DWORD(32768)
            buf = self.ctypes.create_unicode_buffer(size.value)
            if not self.k32.QueryFullProcessImageNameW(h, 0, buf, self.ctypes.byref(size)):
                return ""
            return buf.value
        finally:
            self.k32.CloseHandle(h)

    def terminate(self, pid: int) -> bool:
        h = self._open(pid, self.PROCESS_TERMINATE)
        if not h:
            return False
        try:
            return bool(self.k32.TerminateProcess(h, 1))
        finally:
            self.k32.CloseHandle(h)

    def console_window(self) -> int:
        return int(self.k32.GetConsoleWindow() or 0)

    def ui_language(self) -> int:
        return int(self.k32.GetUserDefaultUILanguage())

    def set_execution_state(self, flags: int) -> int:
        return int(self.k32.SetThreadExecutionState(flags))

    def _new_job(self, flags: int, memory: int = 0) -> Any:
        ctypes, wt = self.ctypes, self.wintypes

        class BASIC(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD),
            ]

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class EXTENDED(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BASIC), ("IoInfo", IO),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        job = self.k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = flags
        info.ProcessMemoryLimit = memory
        if not self.k32.SetInformationJobObject(
            job, self.JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
        ):
            self.k32.CloseHandle(job)
            return None
        return job

    def _kill_job(self) -> Any:
        with self._job_lock:
            if not self._job:
                # Never closed: the handle dies with the server, and with it every child in the job
                self._job = self._new_job(self.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
            return self._job

    def limit_memory(self, most: int) -> bool:
        """This process may take at most `most` bytes. It sets the limit itself: `python.exe` of a virtual environment
        starts the real interpreter as a child, so the parent does not know the process to limit."""
        job = self._new_job(self.JOB_OBJECT_LIMIT_PROCESS_MEMORY, most)
        return bool(job) and bool(self.k32.AssignProcessToJobObject(job, self.k32.GetCurrentProcess()))

    def assign_to_kill_job(self, pid: int) -> bool:
        job = self._kill_job()
        if not job:
            return False
        h = self._open(pid, self.PROCESS_SET_QUOTA | self.PROCESS_TERMINATE)
        if not h:
            return False
        try:
            return bool(self.k32.AssignProcessToJobObject(job, h))
        finally:
            self.k32.CloseHandle(h)

    # power and memory
    def power_status(self) -> tuple[int, int, int] | None:
        ctypes, wt = self.ctypes, self.wintypes

        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [("ACLineStatus", wt.BYTE), ("BatteryFlag", wt.BYTE), ("BatteryLifePercent", wt.BYTE),
                        ("SystemStatusFlag", wt.BYTE), ("BatteryLifeTime", wt.DWORD),
                        ("BatteryFullLifeTime", wt.DWORD)]

        status = SYSTEM_POWER_STATUS()
        if not self.k32.GetSystemPowerStatus(ctypes.byref(status)):
            return None
        return (status.ACLineStatus & 0xFF, status.BatteryFlag & 0xFF, status.BatteryLifePercent & 0xFF)

    def memory_status(self) -> tuple[int, int, int, int, int] | None:
        ctypes, wt = self.ctypes, self.wintypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD), ("ullTotalPhys", ctypes.c_uint64),
                        ("ullAvailPhys", ctypes.c_uint64), ("ullTotalPageFile", ctypes.c_uint64),
                        ("ullAvailPageFile", ctypes.c_uint64), ("ullTotalVirtual", ctypes.c_uint64),
                        ("ullAvailVirtual", ctypes.c_uint64), ("ullAvailExtendedVirtual", ctypes.c_uint64)]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if not self.k32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return (status.dwMemoryLoad, status.ullAvailPhys, status.ullTotalPhys,
                status.ullTotalPageFile, status.ullAvailPageFile)

    def change_time(self, path: str) -> int | None:
        ctypes, wt = self.ctypes, self.wintypes

        class BasicInfo(ctypes.Structure):  # FILE_BASIC_INFO
            _fields_ = [("CreationTime", ctypes.c_int64), ("LastAccessTime", ctypes.c_int64),
                        ("LastWriteTime", ctypes.c_int64), ("ChangeTime", ctypes.c_int64),
                        ("FileAttributes", wt.DWORD)]

        create, info = self.k32.CreateFileW, self.k32.GetFileInformationByHandleEx
        create.restype = wt.HANDLE
        create.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
        info.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD]
        # FILE_READ_ATTRIBUTES, shared with everybody, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
        h = create(path, 0x80, 7, None, 3, 0x02000000, None)
        if h is None or h == wt.HANDLE(-1).value:
            return None
        try:
            basic = BasicInfo()
            if not info(h, 0, ctypes.byref(basic), ctypes.sizeof(basic)):
                return None
            return basic.ChangeTime or None  # 0: a file system without this time (FAT)
        finally:
            self.k32.CloseHandle(h)

    def private_bytes(self, pid: int) -> int | None:
        ctypes, wt = self.ctypes, self.wintypes

        class PMC_EX(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]

        h = self._open(pid, self.PROCESS_QUERY_LIMITED_INFORMATION)
        if not h:
            return None
        try:
            counters = PMC_EX()
            counters.cb = ctypes.sizeof(PMC_EX)
            fn = self.k32.K32GetProcessMemoryInfo
            fn.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]
            if not fn(h, ctypes.byref(counters), counters.cb):
                return None
            return int(counters.PrivateUsage)
        finally:
            self.k32.CloseHandle(h)

    # rights
    def access_list(self, path: str) -> str:
        """Who may do what with a file or folder, in the text form of Windows (SDDL)."""
        ctypes, wt, PTR = self.ctypes, self.wintypes, self.ctypes.c_void_p
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
        advapi.GetNamedSecurityInfoW.restype = wt.DWORD
        advapi.GetNamedSecurityInfoW.argtypes = [wt.LPCWSTR, ctypes.c_int, wt.DWORD] + [ctypes.POINTER(PTR)] * 5
        to_text = advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW
        to_text.restype = wt.BOOL
        to_text.argtypes = [PTR, wt.DWORD, wt.DWORD, ctypes.POINTER(PTR), ctypes.POINTER(wt.DWORD)]
        free = self.k32.LocalFree
        free.restype, free.argtypes = PTR, [PTR]
        file_object, dacl_only, revision = 1, 4, 1
        dacl, rights, text = PTR(), PTR(), PTR()
        code = advapi.GetNamedSecurityInfoW(path, file_object, dacl_only, None, None, ctypes.byref(dacl), None, ctypes.byref(rights))
        if code:
            raise OSError(f"GetNamedSecurityInfo: {code}")
        try:
            if not to_text(rights, revision, dacl_only, ctypes.byref(text), None):
                raise OSError("ConvertSecurityDescriptorToStringSecurityDescriptor failed")
            return ctypes.wstring_at(text.value)
        finally:
            free(text)
            free(rights)

    def make_folder(self, path: str, access_list: str) -> None:
        """Create a folder with its access list (SDDL) in one step."""
        ctypes, wt, PTR = self.ctypes, self.wintypes, self.ctypes.c_void_p

        class Attributes(ctypes.Structure):
            _fields_ = [("length", wt.DWORD), ("descriptor", PTR), ("inherit", wt.BOOL)]

        from_text = ctypes.WinDLL("advapi32", use_last_error=True).ConvertStringSecurityDescriptorToSecurityDescriptorW  # type: ignore[attr-defined]
        from_text.restype = wt.BOOL
        from_text.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(PTR), ctypes.POINTER(wt.DWORD)]
        create, free = self.k32.CreateDirectoryW, self.k32.LocalFree
        create.restype, create.argtypes = wt.BOOL, [wt.LPCWSTR, ctypes.POINTER(Attributes)]
        free.restype, free.argtypes = PTR, [PTR]
        rights, revision = PTR(), 1
        if not from_text(access_list, revision, ctypes.byref(rights), None):
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
        try:
            if not create(path, ctypes.byref(Attributes(ctypes.sizeof(Attributes), rights.value, False))):
                raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
        finally:
            free(rights)

    # a new version of a file
    def replace_file(self, path: str, new: str) -> int:
        """0, or the error code."""
        call, wt = self.k32.ReplaceFileW, self.wintypes
        call.restype = wt.BOOL
        call.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, wt.LPVOID, wt.LPVOID]
        ignore_acl_errors = 0x4  # everything else that cannot be taken over is an error
        return 0 if call(path, new, None, ignore_acl_errors, None, None) else self.ctypes.get_last_error() or 1

    def has_streams(self, path: str) -> bool:
        """Is there more in the file than its content? What Windows does not say counts as yes."""
        ctypes, wt = self.ctypes, self.wintypes

        class Found(ctypes.Structure):
            _fields_ = [("StreamSize", ctypes.c_int64), ("cStreamName", wt.WCHAR * 296)]

        first, following = self.k32.FindFirstStreamW, self.k32.FindNextStreamW
        first.restype, first.argtypes = wt.HANDLE, [wt.LPCWSTR, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
        following.restype, following.argtypes = wt.BOOL, [wt.HANDLE, ctypes.c_void_p]
        self.k32.FindClose.argtypes = [wt.HANDLE]
        found = Found()
        handle = first(path, 0, ctypes.byref(found), 0)
        if handle in (None, ctypes.c_void_p(-1).value):
            return ctypes.get_last_error() not in (38, 87)  # no stream at all, a drive without streams
        try:
            return bool(following(handle, ctypes.byref(found)))  # the first one is the content
        finally:
            self.k32.FindClose(handle)

    # trash
    def drive_type(self, path: str) -> int:
        drive, _ = ntpath.splitdrive(path)
        if not drive:
            return 0
        return int(self.k32.GetDriveTypeW(drive + "\\"))

    def volume(self, path: str) -> tuple[str | None, str | None]:
        """(name, serial number) of the volume that holds `path`."""
        ctypes, wt = self.ctypes, self.wintypes
        call = self.k32.GetVolumeInformationW
        call.restype = wt.BOOL
        call.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p, ctypes.c_void_p, wt.LPWSTR, wt.DWORD]
        name, serial = ctypes.create_unicode_buffer(261), wt.DWORD()
        if not call(ntpath.splitdrive(path)[0] + "\\", name, 261, ctypes.byref(serial), None, None, None, 0):
            return None, None
        return name.value or None, f"{serial.value:08X}" if serial.value else None

    def recycle_bin_disabled(self, path: str) -> bool:
        """True if the Recycle Bin is set to "delete immediately" (globally or for this volume)."""
        import winreg

        base = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket"
        for key_path in (base, base + r"\Volume"):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:  # type: ignore[attr-defined]
                    if key_path == base:
                        try:
                            if winreg.QueryValueEx(key, "NukeOnDelete")[0]:  # type: ignore[attr-defined]
                                return True
                        except OSError:
                            pass
                        continue
                    i = 0
                    while True:
                        try:
                            sub = winreg.EnumKey(key, i)  # type: ignore[attr-defined]
                        except OSError:
                            break
                        i += 1
                        try:
                            with winreg.OpenKey(key, sub) as vol:  # type: ignore[attr-defined]
                                if winreg.QueryValueEx(vol, "NukeOnDelete")[0]:  # type: ignore[attr-defined]
                                    # Volume GUIDs cannot be mapped without more calls: be careful
                                    return True
                        except OSError:
                            continue
            except OSError:
                continue
        return False

    def recycle_capacity(self, path: str) -> int | None:
        """Smallest configured Recycle Bin size in bytes (BitBucket\\Volume\\*\\MaxCapacity, MB).

        Volume GUIDs are not mapped to drives, so the smallest value of all volumes is used.
        None when nothing is readable.
        """
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
        values: list[int] = []
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:  # type: ignore[attr-defined]
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(key, i)  # type: ignore[attr-defined]
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(key, sub) as vol:  # type: ignore[attr-defined]
                            mb = winreg.QueryValueEx(vol, "MaxCapacity")[0]  # type: ignore[attr-defined]
                    except OSError:
                        continue
                    if isinstance(mb, int) and mb >= 0:
                        values.append(mb * 1024 * 1024)
        except OSError:
            return None
        return min(values) if values else None

    def recycle(self, path: str) -> bool:
        ctypes, wt = self.ctypes, self.wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT), ("pFrom", wt.LPCWSTR), ("pTo", wt.LPCWSTR),
                        ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wt.BOOL),
                        ("hNameMappings", wt.LPVOID), ("lpszProgressTitle", wt.LPCWSTR)]

        shell32 = ctypes.WinDLL("shell32", use_last_error=True)  # type: ignore[attr-defined]
        shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
        op = SHFILEOPSTRUCTW()
        op.wFunc = self.FO_DELETE
        # Double-NUL-terminated list with one entry
        op.pFrom = path + "\0"
        op.fFlags = self.FOF_ALLOWUNDO | self.FOF_NOCONFIRMATION | self.FOF_NOERRORUI | self.FOF_SILENT
        result = shell32.SHFileOperationW(ctypes.byref(op))
        return result == 0 and not op.fAnyOperationsAborted


_WINAPI: Any = None


def _winapi() -> Any:
    """The ctypes layer (created on first use; Windows only). Tests monkeypatch this function."""
    global _WINAPI
    if _WINAPI is None:
        _WINAPI = _WinApi()
    return _WINAPI


__all__ = [
    "OS", "IS_MACOS", "IS_LINUX", "IS_WINDOWS", "os_name", "simulate_os", "apple_silicon", "mlx_supported", "small_model_runtime", "exe",
    "LEGACY_HOME", "default_home",
    "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW", "no_window_kwargs", "popen_group_kwargs", "PipeReader", "pid_alive",
    "process_identity", "process_is_own_account", "same_process", "terminate_tree", "terminate_tree_async", "kill_group", "has_console", "kill_with_parent",
    "AwakeHandle", "keep_awake_method", "keep_awake_for_pid", "keep_awake_hold",
    "read_power", "read_memory", "disk_free", "mount_point", "unmounted", "external_drives", "Drive", "drives", "drive_place", "parse_power_supply", "parse_meminfo", "parse_psi", "windows_power",
    "windows_memory",
    "trash_dir_for", "move_to_trash", "RECYCLE_MAX_BYTES", "keep_traits", "same_list", "without_group",
    "close_to_others", "replace_text",
    "AlreadyRunning", "lock_instance", "configure_listen_socket",
    "SHUTDOWN_TOKEN_ENV", "take_shutdown_token", "set_shutdown_handler", "request_shutdown", "ensure_utf8_stdio",
    "process_private_bytes", "limit_self", "only_online",
]


def _guard():
    """What the locks of Windows and Linux need inside the server (docs/MODES.md)."""
    if IS_WINDOWS:
        from . import guard_windows as guard
    else:
        from . import guard_linux as guard
    return guard


def check_network_lock():
    """Windows and Linux: the system must refuse connections to the outside, or this raises."""
    _guard().check_sandbox()


def encrypted_image(home):
    if not IS_MACOS:
        return _guard().encrypted_image(home)
    import plistlib
    data = subprocess.check_output(["/usr/bin/hdiutil", "info", "-plist"], timeout=12)
    return any(image.get("image-encrypted") is True and image.get("owner-uid") == os.getuid()
               and any(item.get("mount-point") == str(home.resolve()) for item in image["system-entities"])
               for image in plistlib.loads(data)["images"])


# Groups with every account of a computer: Everyone, Authenticated Users, Users, Interactive
_ALL_ACCOUNTS = {"WD", "AU", "BU", "IU", "S-1-1-0", "S-1-5-11", "S-1-5-32-545", "S-1-5-4"}


def _all_may_read(access_list: str) -> bool:
    for entry in access_list.split("(")[1:]:
        kind, _, rights, _, _, who, *_ = [*entry.partition(")")[0].split(";"), *[""] * 6]
        if kind != "A" or who not in _ALL_ACCOUNTS:
            continue
        if rights.startswith("0x"):
            if int(rights, 16) & 0x90000001:  # read data, generic read, generic all
                return True
        elif {rights[i:i + 2] for i in range(0, len(rights), 2)} & {"FA", "FR", "GA", "GR", "CC"}:
            return True
    return "NO_ACCESS_CONTROL" in access_list  # a drive without rights, such as exFAT


def create_private_folder(folder: Path) -> None:
    """Create the folder if it is not there. On Windows it takes over the rights of the folder above, and on another drive
    those often let every account in: then a new one is only for this account, the system and administrators.

    The locked modes keep the ordinary way: `modes_windows.py` lets the container in through the folder above."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    if IS_WINDOWS and os.environ.get("STUDIO_MODE") not in ("offline", "enterprise") and not folder.exists() and open_to_all_accounts(folder.parent):
        try:
            from . import guard_windows

            # The account by name, not Python's mode 0o700 (the owner): what an elevated Studio creates belongs to the administrators
            _winapi().make_folder(str(folder), f"D:P(A;OICI;FA;;;{guard_windows.win32().user_sid()})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)")
            return
        except Exception:  # noqa: BLE001 - a drive without rights, a path that is too long
            log.warning("The new folder %s takes over the access rights of the one above", folder.name, exc_info=True)
    folder.mkdir(exist_ok=True)


def open_to_all_accounts(folder: Path) -> bool | None:
    """Windows: does the access list let every account of this computer read the folder? None: not known, or no Windows.

    A folder in the user profile names only the person, the system and the administrators. A new folder on another drive
    takes over from the root of the drive that all users may read it.
    """
    if not IS_WINDOWS:
        return None
    try:
        return _all_may_read(_winapi().access_list(str(folder)))
    except Exception:  # noqa: BLE001
        log.info("The access list of the data folder is not readable", exc_info=True)
        return None


def shared_folder(home):
    """Can other people of this computer read the folder? On Windows its access list says so (guard_windows)."""
    return not IS_WINDOWS and bool(home.stat().st_mode & 0o077)


def enterprise_sockets(root):
    if not IS_MACOS:
        return _guard().sockets(root)
    from . import netwatch
    if root <= 1:
        root = os.getpid()
    # ps is setuid on macOS and cannot be executed from a Seatbelt sandbox.
    import ctypes
    children = ctypes.CDLL("/usr/lib/libproc.dylib").proc_listchildpids
    ids = {root, os.getpid()}
    pending = list(ids)
    while pending:
        buf = (ctypes.c_int * 4096)()
        n = children(pending.pop(), buf, ctypes.sizeof(buf))
        if n < 0 or n >= len(buf):
            raise RuntimeError("Incomplete process tree")
        extra = set(buf[:n]) - ids - {0}
        ids.update(extra)
        pending.extend(extra)
    # -w: a volume of somebody else that lsof cannot read is only a warning and says nothing about Studio.
    result = subprocess.run(["/usr/sbin/lsof", "-w", "-nP", "-a", "-i", "-p", ",".join(map(str, sorted(ids))),
                             "-F", "pcPnT"], capture_output=True, text=True, timeout=5)
    if result.returncode not in (0, 1) or result.stderr:
        raise RuntimeError("Socket audit unavailable")
    return len(ids), [{"pid": s.pid, "protocol": s.protocol} for s in netwatch.parse_lsof(result.stdout)
                      if netwatch.classify([s])]


def kill_now(pid):
    """End one child process at once (a program that opened a connection to the outside)."""
    try:
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))  # Windows: SIGTERM ends it at once as well
    except OSError:  # already gone (Windows has no error of its own for that), or not ours
        pass


def kill_group(proc):
    """End a child started with popen_group_kwargs() and all that runs in its group at once: nothing to save.

    Windows: only the child. What it started goes with it if it used kill_with_parent().
    """
    if proc.returncode is not None:
        return
    try:
        if IS_WINDOWS or not hasattr(os, "killpg"):  # the second: tests that simulate Linux on Windows
            proc.kill()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def end_group(pid):
    """What is left in the group of a child that has ended: `npx` goes, the program it started stays.

    Windows: taskkill /T or the job object took it along."""
    if IS_WINDOWS or not hasattr(os, "killpg"):
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


BROKER_BLOCK = 64 * 1024 * 1024  # same value as OFFSET_UNIT in scripts/studio_modes.py


BROKER_OUTCOME = 0xFFFFFFFF  # same value as OUTCOME in scripts/studio_modes.py


class TransferRefused(Exception):
    """The transfer service got something else than the approved file. Trying again at once does not help."""

    def __init__(self, reason, status=None):
        super().__init__(reason)
        self.reason, self.status = reason, status


def _broker(digest, blocks):
    from . import enterprise
    if IS_MACOS:
        channel = socket.socket(socket.AF_UNIX)
    else:
        channel = _guard().broker_connect(os.environ["STUDIO_BROKER"])
    try:
        channel.settimeout(3)
        if IS_MACOS:
            channel.connect(os.environ["STUDIO_BROKER"])
        channel.sendall(enterprise.broker_key() + digest.encode("ascii") + blocks.to_bytes(4, "big"))
        return channel
    except BaseException:
        channel.close()
        raise


def _broker_outcome(digest):
    """Why a transfer ended early (exit codes of scripts/model_worker.py)."""
    try:
        with _broker(digest, BROKER_OUTCOME) as channel:
            code = (channel.recv(1) or b"\x01")[0]
    except OSError:
        code = 1
    if code == 10:
        raise TransferRefused("checksum")
    if code == 11:
        raise TransferRefused("host_not_allowed")
    if 50 <= code < 250:
        raise TransferRefused("http", code - 50 + 400)
    raise ConnectionError("Managed transfer interrupted")


def broker_chunks(digest, start, size, check):
    """The bytes from `start` (a whole block) to `size` of an approved catalog file.

    Studio sends only the session secret, the catalog checksum and the number of blocks it already has:
    never a URL, a path, a cookie or a prompt.
    """
    with _broker(digest, start // BROKER_BLOCK) as channel:
        channel.settimeout(.5)
        last = time.monotonic()
        size -= start
        while size:
            check()
            try:
                chunk = channel.recv(min(size, 256 * 1024))
            except TimeoutError:
                if time.monotonic() - last > 240:
                    raise
                continue
            if not chunk:
                _broker_outcome(digest)
            last = time.monotonic()
            size -= len(chunk)
            yield chunk


def verify_mode_policy(mode, config):
    """The packaged server checks the machine policy independently of the web and native controls."""
    import runpy
    if os.getenv("STUDIO_UNIFIED") != "1" or mode != os.getenv("STUDIO_MODE"):
        raise PermissionError("Use the Studio launcher")
    if IS_WINDOWS and mode != "standard":
        # Inside the lock Windows hides the policy file. `modes_windows.py serve`, which starts this server,
        # checks it outside, right before.
        if os.getenv("STUDIO_POLICY_CHECKED") != "1":
            raise PermissionError("Use the Studio launcher")
        return
    base = Path(sys.executable).resolve().parents[1 if IS_WINDOWS else 2]
    runpy.run_path(str(base / "studio_modes.py"))["verify_policy"](mode, config)


# ---- Video --------------------------------------------------------------------------------
def h264_encoder() -> tuple[str, dict[str, str]]:
    """(encoder, options) for MP4. The Mac encodes in hardware; elsewhere x264 in software, which
    PyAV brings along on every system (Media Foundation is missing in the Windows N editions)."""
    if IS_MACOS:
        return "h264_videotoolbox", {"allow_sw": "1"}
    return "libx264", {"preset": "veryfast"}
