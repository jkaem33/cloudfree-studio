"""platform_support: every OS branch, tested on any OS by simulating the system.

Windows branches run against a fake `_winapi()` (no ctypes calls), Linux branches
against file trees in tmp_path. Real POSIX/Windows behaviour is tested where the test
runs (skipif for the other systems).
"""

from __future__ import annotations

import asyncio
import errno
import os
import plistlib
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from studio_server import platform_support as ps

POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups and flock")
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="real Windows API")


class FakeWinApi:
    """Records the calls the Windows branch makes; answers like a small Windows."""

    def __init__(self) -> None:
        self.alive: set[int] = set()
        self.starts: dict[int, str] = {}
        self.images: dict[int, str] = {}
        self.console = 0
        self.states: list[int] = []
        self.jobs: list[int] = []
        self.terminated: list[int] = []
        self.power: tuple[int, int, int] | None = (1, 128, 255)
        self.memory: tuple[int, int, int, int, int] | None = (40, 8 * ps.GiB, 16 * ps.GiB, 20 * ps.GiB, 11 * ps.GiB)
        self.drive = ps.DRIVE_FIXED
        self.nuke = False
        self.capacity: int | None = None
        self.recycled: list[str] = []
        self.recycle_ok = True
        self.private: dict[int, int] = {}

    def pid_alive(self, pid):
        return pid in self.alive

    def process_start(self, pid):
        return self.starts.get(pid, "")

    def process_image(self, pid):
        return self.images.get(pid, "")

    def terminate(self, pid):
        self.terminated.append(pid)
        self.alive.discard(pid)
        return True

    def console_window(self):
        return self.console

    def set_execution_state(self, flags):
        self.states.append(flags)
        return 1

    def assign_to_kill_job(self, pid):
        self.jobs.append(pid)
        return True

    def power_status(self):
        return self.power

    def memory_status(self):
        return self.memory

    def private_bytes(self, pid):
        return self.private.get(pid)

    def drive_type(self, path):
        return self.drive

    def recycle_bin_disabled(self, path):
        return self.nuke

    def recycle_capacity(self, path):
        return self.capacity

    def recycle(self, path):
        self.recycled.append(path)
        if not self.recycle_ok:
            return False
        p = Path(path)
        # The bin "takes" the item: move it out of sight
        p.rename(p.parent.parent / f"recycled-{p.name}")
        return True


@pytest.fixture
def win(monkeypatch):
    api = FakeWinApi()
    monkeypatch.setattr(ps, "_winapi", lambda: api)
    with ps.simulate_os("windows"):
        yield api


# ---- OS, names, home ---------------------------------------------------------------
def test_os_flags_match_this_system():
    assert ps.OS == ps._detect_os()
    assert ps._detect_os("darwin") == "macos" and ps._detect_os("linux") == "linux"
    assert ps._detect_os("win32") == "windows" and ps._detect_os("freebsd14") == "other"
    with ps.simulate_os("linux"):
        assert ps.os_name() == "linux" and ps.IS_LINUX and not ps.IS_MACOS and not ps.IS_WINDOWS
        assert ps.apple_silicon() is False and ps.mlx_supported() is False
    assert ps.os_name() == ps._detect_os()


def test_apple_silicon_is_the_old_rule(monkeypatch):
    import platform

    with ps.simulate_os("macos"):
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(platform, "machine", lambda: "arm64")
        assert ps.apple_silicon() and ps.mlx_supported()
        monkeypatch.setattr(platform, "machine", lambda: "x86_64")
        assert not ps.apple_silicon()


def test_exe_adds_suffix_only_on_windows():
    with ps.simulate_os("windows"):
        assert ps.exe("sd-cli") == "sd-cli.exe" and ps.exe("llama-server.EXE") == "llama-server.EXE"
    for name in ("macos", "linux"):
        with ps.simulate_os(name):
            assert ps.exe("sd-cli") == "sd-cli"


def test_default_home_per_os(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("STUDIO_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    with ps.simulate_os("macos"):
        assert ps.default_home() == Path(ps.LEGACY_HOME).expanduser()
    with ps.simulate_os("windows"):
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
        assert ps.default_home() == tmp_path / "Local" / "CloudfreeStudio"
        monkeypatch.delenv("LOCALAPPDATA")
        assert ps.default_home() == Path.home() / "AppData" / "Local" / "CloudfreeStudio"
    with ps.simulate_os("linux"):
        assert ps.default_home() == Path.home() / ".local" / "share" / "cloudfree-studio"
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
        assert ps.default_home() == tmp_path / "xdg" / "cloudfree-studio"
        monkeypatch.setenv("XDG_DATA_HOME", "relative/ignored")
        assert ps.default_home() == Path.home() / ".local" / "share" / "cloudfree-studio"
        # A 1.0 install under ~/Projekte/studio keeps its place
        legacy = Path(ps.LEGACY_HOME).expanduser()
        (legacy / "daten").mkdir(parents=True)
        assert ps.default_home() == legacy
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "own"))
    for name in ("macos", "linux", "windows"):
        with ps.simulate_os(name):
            assert ps.default_home() == tmp_path / "own"
    monkeypatch.setenv("STUDIO_HOME", "")
    with ps.simulate_os("macos"):
        assert ps.default_home() == Path(ps.LEGACY_HOME).expanduser()


def test_config_default_home_delegates(monkeypatch, tmp_path):
    from studio_server import config

    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "x"))
    assert config.default_home() == tmp_path / "x"
    assert config.DEFAULT_HOME == "~/Projekte/studio"


def test_config_json_output(monkeypatch, tmp_path, capsys):
    import json

    from studio_server import config

    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "home"))
    assert config.main(["--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["STUDIO_HOME"] == str(tmp_path / "home") and data["STUDIO_LAYOUT"] == "en"
    assert data["STUDIO_DATA_DIR"] == str(tmp_path / "home" / "data")
    assert data["STUDIO_ENGINE_LINK"] == "current"
    assert config.main(["--shell"]) == 0
    shell = capsys.readouterr().out
    assert f"STUDIO_HOME='{tmp_path / 'home'}'" in shell and len(shell.splitlines()) == len(data)


# ---- Subprocess kwargs and identity ----------------------------------------------------
def test_popen_kwargs_per_os():
    with ps.simulate_os("windows"):
        assert ps.popen_group_kwargs() == {"creationflags": 0x00000200 | 0x08000000}
        assert ps.no_window_kwargs() == {"creationflags": 0x08000000}
    for name in ("macos", "linux"):
        with ps.simulate_os(name):
            assert ps.popen_group_kwargs() == {"start_new_session": True}
            assert ps.no_window_kwargs() == {}
    if sys.platform == "win32":
        assert ps.CREATE_NEW_PROCESS_GROUP == subprocess.CREATE_NEW_PROCESS_GROUP
        assert ps.CREATE_NO_WINDOW == subprocess.CREATE_NO_WINDOW


@POSIX_ONLY
def test_pid_alive_and_identity_posix():
    assert ps.pid_alive(os.getpid())
    assert not ps.pid_alive(0) and not ps.pid_alive(-5) and not ps.pid_alive("x")  # type: ignore[arg-type]
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    assert not ps.pid_alive(proc.pid)
    ident = ps.process_identity(os.getpid())
    assert ident["lstart"] and ident["comm"]
    assert ps.same_process(os.getpid(), {"lstart": ident["lstart"]})
    assert not ps.same_process(os.getpid(), {"lstart": "Thu Jan  1 00:00:00 1970"})


def test_pid_alive_windows_never_uses_os_kill(win, monkeypatch):
    def forbidden(*_a):
        raise AssertionError("os.kill(pid, 0) is CTRL_C_EVENT on Windows")

    monkeypatch.setattr(os, "kill", forbidden)
    win.alive.add(4242)
    assert ps.pid_alive(4242) and not ps.pid_alive(4243)


def test_same_process_rules(monkeypatch):
    ident = {"lstart": "", "comm": ""}
    monkeypatch.setattr(ps, "process_identity", lambda pid: dict(ident))
    for name in ("macos", "linux"):
        with ps.simulate_os(name):
            ident.update(lstart="Mon 10:00", comm="/opt/x/llama-server")
            assert ps.same_process(1, {"lstart": "Mon 10:00"})
            assert not ps.same_process(1, {"lstart": "Mon 11:00"})
            assert ps.same_process(1, {"comm": "/opt/x/llama-server"})
            assert not ps.same_process(1, {"comm": "/opt/y/llama-server"})
            assert ps.same_process(1, {"binary": "llama-server"})
            assert ps.same_process(1, {}, binary_name="llama-server")
            assert not ps.same_process(1, {}, binary_name="sd-cli")
            assert not ps.same_process(1, {})
            ident.update(lstart="", comm="")
            assert not ps.same_process(1, {"lstart": "Mon 10:00"})
            assert not ps.same_process(1, {"binary": "llama-server"})
    with ps.simulate_os("windows"):
        ident.update(lstart="133000000000000000", comm=r"C:\Studio\engine\llama.cpp\b1\LLAMA-SERVER.EXE")
        assert ps.same_process(1, {"lstart": "133000000000000000"})
        assert ps.same_process(1, {"binary": "llama-server.exe"})
        assert ps.same_process(1, {"comm": r"D:\other\llama-server.exe"})
        assert not ps.same_process(1, {"binary": "sd-cli.exe"})


def test_process_identity_windows(win):
    win.starts[7] = "133500000000000000"
    win.images[7] = r"C:\x\sd-cli.exe"
    assert ps.process_identity(7) == {"lstart": "133500000000000000", "comm": r"C:\x\sd-cli.exe"}
    assert ps.process_identity(8) == {"lstart": "", "comm": ""}


def test_kill_with_parent_and_console(win):
    class P:
        pid = 99

    ps.kill_with_parent(P())
    ps.kill_with_parent(object())  # no pid: ignored
    assert win.jobs == [99]
    assert ps.has_console() is False
    win.console = 1234
    assert ps.has_console() is True
    with ps.simulate_os("linux"):
        ps.kill_with_parent(P())
        assert win.jobs == [99] and ps.has_console() is True


# ---- terminate_tree ----------------------------------------------------------------
@POSIX_ONLY
def test_terminate_tree_posix_stops_the_group(tmp_path):
    marker = tmp_path / "child.pid"
    code = (
        "import subprocess, sys, time\n"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(marker)!r}, 'w').write(str(c.pid))\n"
        "time.sleep(60)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", code], **ps.popen_group_kwargs())
    deadline = time.monotonic() + 10
    while not marker.exists() or not marker.read_text():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    grandchild = int(marker.read_text())
    assert ps.terminate_tree(proc, grace=5) is True
    assert proc.poll() is not None
    deadline = time.monotonic() + 5
    while ps.pid_alive(grandchild) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not ps.pid_alive(grandchild)
    assert ps.terminate_tree(proc, grace=1) is True  # already gone


@POSIX_ONLY
def test_terminate_tree_posix_kills_after_grace():
    code = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nprint('ok', flush=True)\ntime.sleep(60)\n"
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, **ps.popen_group_kwargs())
    assert proc.stdout is not None and proc.stdout.readline().strip() == b"ok"
    start = time.monotonic()
    assert ps.terminate_tree(proc, grace=0.3, kill_wait=5) is True
    assert proc.returncode == -signal.SIGKILL and time.monotonic() - start < 5
    proc.stdout.close()


@POSIX_ONLY
def test_terminate_tree_by_pid_posix():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **ps.popen_group_kwargs())
    try:
        # By PID the zombie stays until reaped: reap it in the background
        import threading

        threading.Thread(target=proc.wait, daemon=True).start()
        assert ps.terminate_tree(proc.pid, grace=5) is True
    finally:
        if proc.poll() is None:
            proc.kill()


@POSIX_ONLY
def test_terminate_tree_async_posix():
    async def main():
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "import time; time.sleep(60)", **ps.popen_group_kwargs()
        )
        await ps.terminate_tree_async(proc, grace=5)
        assert proc.returncode is not None
        await ps.terminate_tree_async(proc, grace=5)  # no-op afterwards

    asyncio.run(main())


def test_terminate_tree_windows_uses_taskkill(win, monkeypatch):
    calls: list[list[str]] = []
    killed: list[int] = []

    class FakePopen(subprocess.Popen):
        def __init__(self):  # noqa: D401 - no real process
            self.pid = 321
            self.returncode = None

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            if self.returncode is None:
                raise subprocess.TimeoutExpired("x", timeout)
            return self.returncode

        def kill(self):
            killed.append(self.pid)
            self.returncode = 1

        def send_signal(self, sig):  # pragma: no cover - must not be used
            raise AssertionError("no signals on Windows")

        def __del__(self):
            pass

    def fake_run(argv, **kw):
        calls.append(argv)
        assert kw.get("creationflags") == ps.CREATE_NO_WINDOW
        return subprocess.CompletedProcess(argv, 0)

    def forbidden(*_a):
        raise AssertionError("never os.kill/SIGINT on Windows")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(os, "kill", forbidden)
    proc = FakePopen()
    assert ps.terminate_tree(proc, grace=0.05, kill_wait=0.05) is True
    assert calls and calls[0][0].lower().endswith("taskkill.exe") and calls[0][1:] == ["/PID", "321", "/T", "/F"]
    assert killed == [321]
    # By PID: taskkill, then TerminateProcess through the API
    win.alive.add(555)
    calls.clear()
    assert ps.terminate_tree(555, grace=0.05, kill_wait=0.1) is True
    assert calls[0][1:3] == ["/PID", "555"] and win.terminated == [555]
    assert ps.terminate_tree(556, grace=0.05) is True  # not alive at all


def test_terminate_tree_async_windows(win, monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0))

    class Proc:
        pid = 77
        returncode = None

        async def wait(self):
            while self.returncode is None:
                await asyncio.sleep(0.01)
            return self.returncode

        def kill(self):
            self.returncode = 1

    async def main():
        p = Proc()
        await ps.terminate_tree_async(p, grace=0.05)  # type: ignore[arg-type]
        return p

    p = asyncio.run(main())
    assert p.returncode == 1 and calls[0][1:] == ["/PID", "77", "/T", "/F"]


# ---- Keep awake -------------------------------------------------------------------------
def test_keep_awake_method_per_os(monkeypatch):
    import shutil

    with ps.simulate_os("windows"):
        assert ps.keep_awake_method() == "windows"
    with ps.simulate_os("linux"):
        monkeypatch.setattr(shutil, "which", lambda name: None)
        assert ps.keep_awake_method() is None
        assert ps.keep_awake_for_pid(1, "bild") is None and ps.keep_awake_hold("chat") is None
        monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
        assert ps.keep_awake_method() == "systemd-inhibit"
    with ps.simulate_os("other"):
        assert ps.keep_awake_method() is None


def test_keep_awake_linux_argv(monkeypatch):
    import shutil

    spawned: list[list[str]] = []
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(ps, "_spawn_awake", lambda argv: spawned.append(argv) or "handle")
    with ps.simulate_os("linux"):
        assert ps.keep_awake_for_pid(1234, "bild") == "handle"
        assert ps.keep_awake_hold("chat") == "handle"
    assert spawned[0] == ["/usr/bin/systemd-inhibit", "--what=sleep:idle", "--who=Cloudfree Studio", "--why=bild",
                          "--mode=block", "/usr/bin/tail", "--pid=1234", "-f", "/dev/null"]
    # hold waits for the server itself: a crash ends it too
    assert spawned[1][-3] == f"--pid={os.getpid()}" and "--why=chat" in spawned[1]


def test_keep_awake_windows_thread(win):
    handle = ps.keep_awake_for_pid(4000, "bild")
    assert handle is not None and handle.active()
    assert win.states[0] == ps.ES_CONTINUOUS | ps.ES_SYSTEM_REQUIRED
    handle.release()
    assert not handle.active() and win.states[-1] == ps.ES_CONTINUOUS
    # for_pid ends by itself when the process ends
    win.alive.add(4001)
    h2 = ps._ThreadAwake(4001, "bild", poll=0.02)
    assert h2.active()
    win.alive.discard(4001)
    deadline = time.monotonic() + 3
    while h2.active() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not h2.active() and win.states[-1] == ps.ES_CONTINUOUS
    hold = ps.keep_awake_hold("chat")
    assert hold is not None and hold.active()
    hold.release()


@POSIX_ONLY
def test_keep_awake_process_handle_posix(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **ps.popen_group_kwargs())
    handle = ps._ProcessAwake(proc)
    assert handle.active() and handle.poll() is None and handle.pid == proc.pid
    handle.release()
    assert not handle.active()


# ---- Power, memory, disk ---------------------------------------------------------------
def _supply(root: Path, name: str, **files: str) -> None:
    d = root / name
    d.mkdir(parents=True)
    for key, value in files.items():
        (d / key).write_text(value + "\n")


def test_parse_power_supply_laptop_on_battery(tmp_path):
    _supply(tmp_path, "AC", type="Mains", online="0")
    _supply(tmp_path, "BAT0", type="Battery", capacity="42", status="Discharging", present="1")
    _supply(tmp_path, "hidpp_battery_0", type="Battery", scope="Device", capacity="5", status="Discharging")
    assert ps.parse_power_supply(tmp_path) == {"source": "akku", "percent": 42, "charging": False, "has_battery": True}


def test_parse_power_supply_charging_and_two_batteries(tmp_path):
    _supply(tmp_path, "ADP1", type="Mains", online="1")
    _supply(tmp_path, "BAT0", type="Battery", capacity="80", status="Charging")
    _supply(tmp_path, "BAT1", type="Battery", capacity="60", status="Full")
    info = ps.parse_power_supply(tmp_path)
    assert info == {"source": "netzteil", "percent": 70, "charging": True, "has_battery": True}


def test_parse_power_supply_desktop_and_no_supply_entry(tmp_path):
    assert ps.parse_power_supply(tmp_path / "missing") == ps._empty_power()
    _supply(tmp_path / "desk", "ucsi-source-psy-1", type="USB", online="0")
    assert ps.parse_power_supply(tmp_path / "desk") == {"source": "netzteil", "percent": None, "charging": None,
                                                        "has_battery": False}
    _supply(tmp_path / "nb", "BAT0", type="Battery", capacity="101", status="Discharging")
    assert ps.parse_power_supply(tmp_path / "nb")["source"] == "akku"
    assert ps.parse_power_supply(tmp_path / "nb")["percent"] == 100
    _supply(tmp_path / "nb2", "BAT0", type="Battery", capacity="50", status="Not charging")
    assert ps.parse_power_supply(tmp_path / "nb2")["source"] == "netzteil"
    _supply(tmp_path / "gone", "BAT0", type="Battery", present="0", capacity="50")
    assert ps.parse_power_supply(tmp_path / "gone")["has_battery"] is False


MEMINFO = """MemTotal:       32768000 kB
MemFree:         1000000 kB
MemAvailable:   20000000 kB
Buffers:          100000 kB
SwapTotal:       8000000 kB
SwapFree:        7000000 kB
"""


def test_parse_meminfo_and_psi():
    info = ps.parse_meminfo(MEMINFO)
    assert info == {"available": 20000000 * 1024, "total": 32768000 * 1024, "pressure": None,
                    "swap_used": 1000000 * 1024}
    assert ps.parse_meminfo("") == ps._empty_memory()
    calm = "some avg10=0.00 avg60=0.10 avg300=0.00 total=1\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n"
    raised = "some avg10=25.50 avg60=3.00 avg300=1.00 total=9\nfull avg10=2.00 avg60=0.00 avg300=0.00 total=0\n"
    critical = "some avg10=60.00 avg60=3.00 avg300=1.00 total=9\nfull avg10=12.00 avg60=0.00 avg300=0.00 total=0\n"
    assert ps.parse_psi(calm) == "normal"
    assert ps.parse_psi(raised) == "erhoeht"
    assert ps.parse_psi(critical) == "kritisch"
    assert ps.parse_psi("") is None and ps.parse_psi("garbage") is None


def test_windows_structs():
    assert ps.windows_power(1, 128, 255) == {"source": "netzteil", "percent": None, "charging": None,
                                             "has_battery": False}
    assert ps.windows_power(255, 255, 255)["source"] == "netzteil"
    assert ps.windows_power(0, 1, 64) == {"source": "akku", "percent": 64, "charging": False, "has_battery": True}
    assert ps.windows_power(1, 8 | 2, 30) == {"source": "netzteil", "percent": 30, "charging": True,
                                              "has_battery": True}
    assert ps.windows_power(255, 1, 255)["source"] is None
    gb = ps.GiB
    m = ps.windows_memory(50, 8 * gb, 16 * gb, 24 * gb, 14 * gb)
    assert m == {"available": 8 * gb, "total": 16 * gb, "pressure": "normal", "swap_used": 2 * gb}
    assert ps.windows_memory(86, 1, 2, 2, 1)["pressure"] == "erhoeht"
    assert ps.windows_memory(97, 1, 2, 2, 1)["pressure"] == "kritisch"
    assert ps.windows_memory(10, 8, 16, 16, 8)["swap_used"] == 0


def test_read_power_and_memory_dispatch(tmp_path, monkeypatch, win):
    assert ps.read_power() == {"source": "netzteil", "percent": None, "charging": None, "has_battery": False}
    assert ps.read_memory()["pressure"] == "normal"
    win.power = None
    win.memory = None
    assert ps.read_power() == ps._empty_power() and ps.read_memory() == ps._empty_memory()
    with ps.simulate_os("linux"):
        _supply(tmp_path / "ps", "BAT0", type="Battery", capacity="10", status="Discharging")
        (tmp_path / "meminfo").write_text(MEMINFO)
        (tmp_path / "psi").write_text("some avg10=30.00 avg60=0 avg300=0 total=1\n")
        monkeypatch.setattr(ps, "POWER_SUPPLY", tmp_path / "ps")
        monkeypatch.setattr(ps, "PROC_MEMINFO", tmp_path / "meminfo")
        monkeypatch.setattr(ps, "PROC_PSI_MEMORY", tmp_path / "psi")
        assert ps.read_power()["percent"] == 10
        mem = ps.read_memory()
        assert mem["available"] == 20000000 * 1024 and mem["pressure"] == "erhoeht"
        monkeypatch.setattr(ps, "PROC_PSI_MEMORY", tmp_path / "no-psi")
        assert ps.read_memory()["pressure"] is None
    with ps.simulate_os("other"):
        assert ps.read_power() == ps._empty_power()


def test_disk_free(tmp_path):
    assert isinstance(ps.disk_free(tmp_path / "not" / "there"), int)


def test_process_private_bytes(win):
    win.private[5] = 123456
    assert ps.process_private_bytes(5) == 123456
    with ps.simulate_os("linux"):
        assert ps.process_private_bytes(5) is None


# ---- Trash -------------------------------------------------------------------------------
def test_trash_linux_freedesktop(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_TRASH_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    item = tmp_path / "models" / "Old Model"
    item.mkdir(parents=True)
    (item / "w.gguf").write_text("x")
    with ps.simulate_os("linux"):
        assert ps.trash_dir_for(item) == tmp_path / "share" / "Trash"
        target = ps.move_to_trash(item)
    assert target == tmp_path / "share" / "Trash" / "files" / "Old Model"
    assert (target / "w.gguf").read_text() == "x" and not item.exists()
    info = (tmp_path / "share" / "Trash" / "info" / "Old Model.trashinfo").read_text()
    assert info.startswith("[Trash Info]\nPath=") and "Old%20Model" in info and "DeletionDate=" in info


def test_trash_explicit_dir_on_every_os(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(tmp_path / "bin"))
    for name in ("macos", "linux", "windows"):
        item = tmp_path / f"f-{name}.txt"
        item.write_text(name)
        with ps.simulate_os(name):
            assert ps.trash_dir_for(item) == tmp_path / "bin"
            target = ps.move_to_trash(item)
        assert target == tmp_path / "bin" / f"f-{name}.txt" and target.read_text() == name
    # Same name again: a unique name, never an overwrite
    again = tmp_path / "f-macos.txt"
    again.write_text("2")
    with ps.simulate_os("macos"):
        second = ps.move_to_trash(again)
    assert second is not None and second != tmp_path / "bin" / "f-macos.txt" and second.read_text() == "2"
    with pytest.raises(FileNotFoundError):
        ps.move_to_trash(tmp_path / "missing")


def test_trash_windows_recycle_bin_and_fallbacks(tmp_path, monkeypatch, win):
    monkeypatch.delenv("STUDIO_TRASH_DIR", raising=False)
    folder = tmp_path / "models"
    folder.mkdir()
    small = folder / "small.gguf"
    small.write_bytes(b"x" * 10)
    assert ps.trash_dir_for(small) is None
    assert ps.move_to_trash(small) is None  # Recycle Bin: no stable path
    assert win.recycled == [os.path.abspath(small)] and not small.exists()
    # Too large for a safe Recycle Bin move: next to it in .trash, never deleted
    monkeypatch.setattr(ps, "RECYCLE_MAX_BYTES", 5)
    big = folder / "big.gguf"
    big.write_bytes(b"x" * 10)
    target = ps.move_to_trash(big)
    assert target == folder / ".trash" / "big.gguf" and target.read_bytes() == b"x" * 10
    monkeypatch.setattr(ps, "RECYCLE_MAX_BYTES", 1 << 30)
    # Removable/network drive, "delete immediately" set, or the bin failed: .trash as well
    # A bin set smaller than the item would delete it for good: .trash too
    for setup in ({"drive": 2}, {"nuke": True}, {"recycle_ok": False}, {"capacity": 0}):
        win.drive, win.nuke, win.recycle_ok, win.capacity = ps.DRIVE_FIXED, False, True, None
        for key, value in setup.items():
            setattr(win, key, value)
        item = folder / f"item-{len(win.recycled)}-{sorted(setup)[0]}"
        item.mkdir()
        (item / "a").write_text("a")
        moved = ps.move_to_trash(item)
        assert moved is not None and moved.parent == folder / ".trash" and (moved / "a").read_text() == "a"


@POSIX_ONLY
def test_a_new_trash_is_only_for_this_account(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_TRASH_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    item = tmp_path / "letter.txt"
    item.write_text("x")
    before = os.umask(0o022)
    try:
        with ps.simulate_os("linux"):
            target = ps.move_to_trash(item)
    finally:
        os.umask(before)
    trash = tmp_path / "share" / "Trash"
    assert target == trash / "files" / "letter.txt"
    assert [stat.S_IMODE(p.stat().st_mode) for p in (trash, trash / "files", trash / "info")] == [0o700] * 3
    assert stat.S_IMODE((trash / "info" / "letter.txt.trashinfo").stat().st_mode) == 0o600


def _other_drive(monkeypatch, trash: Path) -> None:
    """Every move into `trash` fails as it does between two drives."""
    real = os.replace

    def replace(src, dst, **more):
        if Path(dst).is_relative_to(trash):
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
        return real(src, dst, **more)

    monkeypatch.setattr(os, "replace", replace)


@pytest.mark.parametrize("system", ["linux", "macos", "windows"])
def test_a_trash_folder_that_is_a_link_is_not_followed(tmp_path, monkeypatch, win, system):
    monkeypatch.delenv("STUDIO_TRASH_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    if system != "windows":
        monkeypatch.setattr(ps, "trash_dir_for", lambda path: tmp_path / "share" / "Trash")
    _other_drive(monkeypatch, tmp_path / "share")
    win.drive = 2  # Windows: a drive without a Recycle Bin
    folder, elsewhere = tmp_path / "folder", tmp_path / "elsewhere"
    folder.mkdir()
    elsewhere.mkdir()
    item = folder / "run.sh"
    item.write_text("x")
    try:
        os.symlink(elsewhere, folder / ".trash", target_is_directory=True)
    except OSError:
        pytest.skip("this account may not make links")
    with ps.simulate_os(system):
        with pytest.raises(OSError, match="is a link"):
            ps.move_to_trash(item)
        assert item.read_text() == "x" and not any(elsewhere.iterdir())
        assert not [p for p in (tmp_path / "share").rglob("*") if p.is_file()]  # no note about a file that is not there
        os.unlink(folder / ".trash")
        assert ps.move_to_trash(item) == folder / ".trash" / "run.sh"
    assert (folder / ".trash" / "run.sh").read_text() == "x" and not item.exists()


# ---- A new version of a file -----------------------------------------------------------------
class Replacing(FakeWinApi):
    def __init__(self, errors: list[int], streams: bool = False):
        super().__init__()
        self.errors, self.streams = errors, streams

    def replace_file(self, path, new):
        if self.errors:
            return self.errors.pop(0)
        os.replace(new, path)
        return 0

    def has_streams(self, path):
        return self.streams


@pytest.mark.parametrize("errors, streams, replaced", [
    ([], True, True),
    ([32, 32], True, True),  # open in another program for a moment
    ([50] * 9, False, True),  # a drive that cannot do it: nothing to lose
    ([50] * 9, True, False),  # the mark of a download would be lost without a word
])
def test_a_new_version_on_windows(tmp_path, monkeypatch, errors, streams, replaced):
    monkeypatch.setattr(ps, "_winapi", lambda: Replacing(errors, streams))
    path, new = tmp_path / "a.txt", tmp_path / "new"
    path.write_text("old")
    new.write_text("new")
    if replaced:
        ps.replace_text(path, new)
        assert path.read_text() == "new" and not new.exists()
    else:
        with pytest.raises(PermissionError):
            ps.replace_text(path, new)
        assert path.read_text() == "old" and new.read_text() == "new"


@pytest.mark.skipif(sys.platform != "win32", reason="real calls of Windows")
def test_a_new_version_on_real_windows(tmp_path):
    path, new = tmp_path / "a.txt", tmp_path / "new"
    path.write_text("old")
    assert not ps._winapi().has_streams(str(path))
    with open(f"{path}:Zone.Identifier", "w") as f:
        f.write("[ZoneTransfer]\nZoneId=3\n")
    assert ps._winapi().has_streams(str(path))
    os.utime(path, (1_000_000_000, 1_000_000_000))
    created = path.stat().st_birthtime
    new.write_text("new")
    ps.replace_text(path, new)
    assert path.read_text() == "new" and not new.exists()
    with open(f"{path}:Zone.Identifier") as f:
        assert "ZoneId=3" in f.read()
    assert path.stat().st_birthtime == created and path.stat().st_mtime > 1_500_000_000


# ---- Lock, socket, shutdown, console ------------------------------------------------------
@POSIX_ONLY
def test_lock_instance_posix(tmp_path):
    lock = tmp_path / "data" / "studio.lock"
    fd = ps.lock_instance(lock)
    try:
        assert lock.read_text().strip() == str(os.getpid())
        with pytest.raises(ps.AlreadyRunning) as exc:
            ps.lock_instance(lock)
        assert str(exc.value) == str(os.getpid())
    finally:
        os.close(fd)
    fd2 = ps.lock_instance(lock)  # free again after the holder ends
    os.close(fd2)


@POSIX_ONLY
def test_lock_instance_needs_no_space_for_an_existing_file(tmp_path, monkeypatch):
    lock = tmp_path / "studio.lock"
    lock.write_text("12345\n")  # left by the last start

    def full(*_):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(ps.os, "pwrite", full)
    fd = ps.lock_instance(lock)
    try:
        with pytest.raises(ps.AlreadyRunning) as exc:
            ps.lock_instance(lock)
        assert str(exc.value) == ""  # no PID is better than the one of the last start
    finally:
        os.close(fd)


def test_studio_server_lock_api_is_unchanged(tmp_path):
    import studio_server

    assert studio_server.AlreadyRunning is ps.AlreadyRunning
    assert callable(studio_server.acquire_instance_lock)


@WINDOWS_ONLY
def test_lock_instance_windows_real(tmp_path):
    lock = tmp_path / "data" / "studio.lock"
    fd = ps.lock_instance(lock)
    try:
        with pytest.raises(ps.AlreadyRunning) as exc:
            ps.lock_instance(lock)
        assert str(exc.value) == str(os.getpid())
    finally:
        os.close(fd)


class FakeSocket:
    def __init__(self):
        self.options: list[tuple[int, int, int]] = []

    def setsockopt(self, level, option, value):
        self.options.append((level, option, value))


def test_configure_listen_socket(monkeypatch):
    sock = FakeSocket()
    with ps.simulate_os("linux"):
        ps.configure_listen_socket(sock)  # type: ignore[arg-type]
    assert sock.options == [(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)]
    sock = FakeSocket()
    monkeypatch.setattr(socket, "SO_EXCLUSIVEADDRUSE", -5, raising=False)
    with ps.simulate_os("windows"):
        ps.configure_listen_socket(sock)  # type: ignore[arg-type]
    assert sock.options == [(socket.SOL_SOCKET, -5, 1)]  # never SO_REUSEADDR on Windows


def test_loopback_sockets_still_bind():
    import studio_server

    socks = studio_server.loopback_sockets("127.0.0.1", 0)
    try:
        assert socks and socks[0].getsockname()[0] == "127.0.0.1"
    finally:
        for s in socks:
            s.close()


def test_loopback_sockets_without_ipv6(monkeypatch):
    """A kernel without IPv6 (ipv6.disable=1, many containers) refuses the socket itself, not only the bind."""
    import studio_server

    real = socket.socket

    def no_ipv6(family=socket.AF_INET, *args, **kwargs):
        if family == socket.AF_INET6:
            raise OSError(errno.EAFNOSUPPORT, "Address family not supported by protocol")
        return real(family, *args, **kwargs)

    monkeypatch.setattr(studio_server.socket, "socket", no_ipv6)
    socks = studio_server.loopback_sockets("127.0.0.1", 0)
    try:
        assert [s.getsockname()[0] for s in socks] == ["127.0.0.1"]
    finally:
        for s in socks:
            s.close()
    with pytest.raises(OSError):
        studio_server.loopback_sockets("::1", 0)


class SecondAddress:
    """`::1` as a test needs it, next to the real 127.0.0.1: `bind` raises these errors, one after the other."""

    def __init__(self, monkeypatch, *codes):
        import studio_server

        self.codes, self.closed, self.first, real = list(codes), 0, [], socket.socket

        def make(family=socket.AF_INET, *args, **kwargs):
            if family == socket.AF_INET6:
                return self
            self.first.append(real(family, *args, **kwargs))
            return self.first[-1]

        monkeypatch.setattr(studio_server.socket, "socket", make)

    def bind(self, address):
        assert address[0] == "::1"
        code = self.codes.pop(0)
        if code:
            raise OSError(code, os.strerror(code))

    def close(self):
        self.closed += 1

    def getsockname(self):
        return ("::1", 1)

    def setsockopt(self, *_):
        pass

    listen = setblocking = setsockopt


@pytest.mark.parametrize("code", [errno.EADDRINUSE, errno.EACCES])
def test_no_start_while_somebody_else_holds_the_second_address(monkeypatch, code):
    """A browser tries ::1 first for http://localhost: whoever holds it would answer in Studio's name."""
    import studio_server

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    second = SecondAddress(monkeypatch, code)
    with pytest.raises(OSError) as failed:
        studio_server.loopback_sockets("127.0.0.1", port)
    assert failed.value.errno == code and failed.value.filename == "::1"
    assert second.closed == 1 and [s.fileno() for s in second.first] == [-1]  # nothing stays open


@pytest.mark.parametrize("code", [errno.EADDRNOTAVAIL, errno.EPERM])
def test_a_computer_without_the_second_address_starts(monkeypatch, code):
    import studio_server

    second = SecondAddress(monkeypatch, code)
    (only,) = studio_server.loopback_sockets("127.0.0.1", 0)
    assert only.getsockname()[0] == "127.0.0.1" and second.closed == 1
    only.close()


def test_any_free_port_is_one_that_is_free_at_both_addresses(monkeypatch):
    import studio_server

    second = SecondAddress(monkeypatch, errno.EADDRINUSE, errno.EADDRINUSE, 0)
    first, other = studio_server.loopback_sockets("127.0.0.1", 0)
    assert other is second and first is second.first[2] and [s.fileno() for s in second.first[:2]] == [-1, -1]
    first.close()


def test_a_real_socket_on_the_second_address_is_found():
    """Bound and silent: a try to connect finds nobody, so only the bind of Studio's own socket can notice it."""
    import studio_server

    try:
        thief = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        thief.bind(("::1", 0))
    except OSError:
        pytest.skip("no IPv6 here")
    with thief:
        port = thief.getsockname()[1]
        assert not studio_server.port_answers(port)
        with pytest.raises(OSError) as failed:
            studio_server.loopback_sockets("127.0.0.1", port)
    assert failed.value.filename == "::1"


def test_the_account_of_a_process():
    """With the real system: our own child is ours, the first process of the system is not."""
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        assert ps.process_is_own_account(os.getpid()) and ps.process_is_own_account(child.pid)
        if sys.platform == "win32":
            assert not ps.process_is_own_account(4)  # the kernel
        elif sys.platform == "darwin" and os.getuid():
            assert not ps.process_is_own_account(1)
    finally:
        child.communicate(b"\n")
    assert not ps.process_is_own_account(-1)
    if sys.platform != "win32":  # there an ended process can be asked as long as somebody (`child`) has a handle
        assert not ps.process_is_own_account(child.pid)


def test_the_account_of_a_process_on_each_system(monkeypatch):
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)
    fields = {"uid": "501", "ruid": "501"}
    monkeypatch.setattr(ps, "_ps_field", lambda pid, name: fields[name])
    with ps.simulate_os("macos"):
        assert ps.process_is_own_account(7)
        fields["ruid"] = "502"  # somebody else started a program that runs with our rights
        assert not ps.process_is_own_account(7)
        fields.update(uid="", ruid="")
        assert not ps.process_is_own_account(7)
    lines = {"now": b""}
    monkeypatch.setattr(ps.Path, "read_bytes", lambda path: lines["now"])
    with ps.simulate_os("linux"):
        # the first line is the name, which the program chooses
        for name, uids, own in ((b"x", b"501\t501\t501\t501", True), (b"x", b"501\t0\t0\t0", False), (b"\x0cUid: 501 501 501", b"502\t502\t502\t502", False)):
            lines["now"] = b"Name:\t" + name + b"\nUmask:\t0022\nUid:\t" + uids + b"\nGid:\t501\t501\t501\t501\n"
            assert ps.process_is_own_account(7) is own
    from studio_server import guard_windows

    with ps.simulate_os("windows"):
        monkeypatch.setattr(guard_windows, "win32", lambda: SimpleNamespace(own_account=lambda pid: pid == 7))
        assert ps.process_is_own_account(7) and not ps.process_is_own_account(8)
        monkeypatch.setattr(guard_windows, "win32", lambda: None)
        assert not ps.process_is_own_account(7)


def test_shutdown_token_and_handler(monkeypatch):
    monkeypatch.setenv(ps.SHUTDOWN_TOKEN_ENV, "short")
    assert ps.take_shutdown_token() is None and ps.SHUTDOWN_TOKEN_ENV not in os.environ
    token = "a" * 64
    monkeypatch.setenv(ps.SHUTDOWN_TOKEN_ENV, token)
    assert ps.take_shutdown_token() == token and ps.SHUTDOWN_TOKEN_ENV not in os.environ
    assert ps.take_shutdown_token() is None
    called: list[int] = []
    ps.set_shutdown_handler(None)
    assert ps.request_shutdown() is False
    ps.set_shutdown_handler(lambda: called.append(1))
    try:
        assert ps.request_shutdown() is True and called == [1]
        ps.set_shutdown_handler(lambda: 1 / 0)
        assert ps.request_shutdown() is False
    finally:
        ps.set_shutdown_handler(None)


def test_ensure_utf8_stdio(monkeypatch):
    class Stream:
        def __init__(self):
            self.args = None

        def reconfigure(self, **kw):
            self.args = kw

    out, err = Stream(), Stream()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    with ps.simulate_os("linux"):
        ps.ensure_utf8_stdio()
    assert out.args is None
    with ps.simulate_os("windows"):
        ps.ensure_utf8_stdio()
    assert out.args == {"encoding": "utf-8", "errors": "replace"} and err.args == out.args


# ---- Real Windows (CI only) --------------------------------------------------------------
@WINDOWS_ONLY
def test_windows_real_process_control(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **ps.popen_group_kwargs())
    ps.kill_with_parent(proc)
    assert ps.pid_alive(proc.pid)
    ident = ps.process_identity(proc.pid)
    assert ident["lstart"] and ident["comm"].lower().endswith(".exe")
    assert ps.same_process(proc.pid, ident)
    assert ps.terminate_tree(proc, grace=1) is True
    assert not ps.pid_alive(proc.pid)


@WINDOWS_ONLY
def test_windows_real_recycle_bin(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_TRASH_DIR", raising=False)
    item = tmp_path / "recycle-me.txt"
    item.write_text("x")
    result = ps.move_to_trash(item)
    assert not item.exists()
    assert result is None or result.exists()  # Recycle Bin, or .trash on a drive without one


@WINDOWS_ONLY
def test_windows_real_power_and_memory():
    mem = ps.read_memory()
    assert mem["total"] and mem["available"] and mem["pressure"] in ("normal", "erhoeht", "kritisch")
    assert ps.read_power()["source"] in ("netzteil", "akku", None)
    handle = ps.keep_awake_hold("test")
    assert handle is not None
    handle.release()


# ---- Path keys: "/" on every OS ------------------------------------------------------------
# This Mac cannot run Windows, so the Windows side is checked with PureWindowsPath inputs
# (the same objects Path produces there).
def test_relative_key_uses_slashes_for_windows_paths():
    from pathlib import PureWindowsPath as W

    home = W(r"C:\Users\x\Studio")
    assert ps.relative_key(W(r"C:\Users\x\Studio\modelle\Qwen\model.safetensors"), home) == "modelle/Qwen/model.safetensors"
    assert ps.relative_key(W(r"C:\Users\x\Studio\daten\logs\studio.log"), home) == "daten/logs/studio.log"
    assert ps.relative_key(W(r"D:\Modelle\a.ckpt"), home) is None
    assert ps.path_key(W(r"C:\Users\x\Studio\modelle\a.ckpt"), home) == "modelle/a.ckpt"
    assert ps.path_key(W(r"D:\Modelle\a.ckpt"), home) == "D:/Modelle/a.ckpt"


def test_relative_key_on_posix_paths_is_unchanged(tmp_path):
    from pathlib import PurePosixPath as P

    assert ps.relative_key(P("/Users/x/Studio/modelle/a.ckpt"), P("/Users/x/Studio")) == "modelle/a.ckpt"
    assert ps.path_key(P("/Volumes/Ext/a.ckpt"), P("/Users/x/Studio")) == "/Volumes/Ext/a.ckpt"
    assert ps.path_key(tmp_path / "modelle" / "a.ckpt", tmp_path) == "modelle/a.ckpt"
    assert ps.path_key(str(tmp_path / "modelle" / "a.ckpt"), str(tmp_path)) == "modelle/a.ckpt"


def test_stored_key_repairs_windows_backslashes_only_on_windows():
    assert ps.stored_key("modelle\\Tiny-MLX\\config.json", sep="\\") == "modelle/Tiny-MLX/config.json"
    assert ps.stored_key("modelle/a.ckpt", sep="\\") == "modelle/a.ckpt"
    # on macOS and Linux "\" is a valid character in a file name
    assert ps.stored_key("modelle/a\\b.ckpt", sep="/") == "modelle/a\\b.ckpt"


def test_windows_written_manifest_keys_are_read_as_slashes(tmp_path, monkeypatch):
    import json

    from studio_server import integrity

    manifest_file = tmp_path / "manifest.json"
    entry = {"size": 3, "mtime_ns": 0, "sha256": "0" * 64}
    manifest_file.write_text(json.dumps({"version": 1, "files": {"modelle\\a.ckpt": entry}}))
    monkeypatch.setattr(integrity, "stored_key", lambda key: ps.stored_key(key, sep="\\"))
    manifest = integrity.ModelManifest(manifest_file, [tmp_path / "modelle"], base=tmp_path)
    assert list(manifest.entries) == ["modelle/a.ckpt"]


def test_knowledge_and_diagnostics_paths_use_slashes_for_windows_paths():
    from pathlib import PureWindowsPath as W

    from studio_server.app import _home_relative
    from studio_server.knowledge import _shown_path

    folder = W(r"C:\Users\x\Dokumente")
    assert _shown_path("Dokumente", W(r"C:\Users\x\Dokumente\Verträge\mietvertrag.md"), folder) == (
        "Dokumente/Verträge/mietvertrag.md")
    assert _shown_path("Dokumente", folder, folder) == "Dokumente"
    home = W(r"C:\Users\x\Studio")
    assert _home_relative(home, W(r"C:\Users\x\Studio\daten\logs\studio.log")) == "daten/logs/studio.log"
    assert _home_relative(home, None) is None


@pytest.mark.parametrize("system", ["windows", "darwin"])
def test_a_folder_that_is_being_scanned_is_renamed_a_moment_later(tmp_path, monkeypatch, system):
    """Windows refuses to rename a folder while the virus scanner reads the program in it."""
    folder = tmp_path / "build"
    folder.mkdir()
    real, tries = os.replace, []

    def refused_twice(src, dst):
        tries.append(src)
        if len(tries) < 3:
            raise PermissionError(5, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(ps, "IS_WINDOWS", system == "windows")
    monkeypatch.setattr(ps.os, "replace", refused_twice)
    if system == "windows":
        ps.rename(folder, tmp_path / "final")
        assert (tmp_path / "final").is_dir() and len(tries) == 3
        monkeypatch.setattr(ps, "RENAME_PATIENCE", 0.0)  # it does not try forever
        tries.clear()
        with pytest.raises(PermissionError):
            ps.rename(tmp_path / "final", folder)
    else:
        with pytest.raises(PermissionError):
            ps.rename(folder, tmp_path / "final")
        assert len(tries) == 1


# ---- Windows: who may read the data folder -----------------------------------------------------
@pytest.mark.parametrize("rights, everybody", [
    # a folder in the user profile
    ("D:AI(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-1-2-3-1001)", False),
    # a new folder on another drive: the rights of its root
    ("D:AI(A;ID;FA;;;BA)(A;OICIIOID;GA;;;BA)(A;ID;0x1301bf;;;AU)(A;OICIIOID;SDGXGWGR;;;AU)(A;OICIID;0x1200a9;;;BU)", True),
    ("D:PAI(A;OICI;FA;;;SY)(A;OICI;FR;;;WD)", True),
    ("D:(A;;GRGX;;;S-1-5-32-545)", True),
    ("D:(D;;FA;;;BU)(A;;0x100002;;;BU)(A;;SDRC;;;WD)(A;;FA;;;SY)", False),  # refused, and rights that read nothing
    ("D:NO_ACCESS_CONTROL", True),  # a drive without rights
    ("D:P", False),
])
def test_open_to_all_accounts(monkeypatch, rights, everybody):
    monkeypatch.setattr(ps, "_winapi", lambda: SimpleNamespace(access_list=lambda path: rights))
    with ps.simulate_os("windows"):
        assert ps.open_to_all_accounts(Path("x")) is everybody


def test_open_to_all_accounts_when_nobody_can_say(monkeypatch):
    def broken():
        raise OSError("no")

    monkeypatch.setattr(ps, "_winapi", broken)
    with ps.simulate_os("windows"):
        assert ps.open_to_all_accounts(Path("x")) is None
    with ps.simulate_os("linux"):
        assert ps.open_to_all_accounts(Path("x")) is None


def test_a_new_data_folder_does_not_take_over_that_everybody_may_read_it(tmp_path, monkeypatch, caplog):
    from studio_server import guard_windows

    made, rights = [], {"above": "D:(A;OICI;FR;;;BU)"}

    def make_folder(path, access_list):
        if "fails" in path:
            raise OSError("no")
        made.append((Path(path).name, access_list))
        os.mkdir(path)

    monkeypatch.setattr(ps, "_winapi", lambda: SimpleNamespace(access_list=lambda path: rights["above"], make_folder=make_folder))
    monkeypatch.setattr(guard_windows, "win32", lambda: SimpleNamespace(user_sid=lambda: "S-1-5-21-7"))
    monkeypatch.delenv("STUDIO_MODE", raising=False)
    with ps.simulate_os("windows"):
        ps.create_private_folder(tmp_path / "new" / "data")
        assert made == [("data", "D:P(A;OICI;FA;;;S-1-5-21-7)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)")]
        (tmp_path / "there").mkdir()
        ps.create_private_folder(tmp_path / "there")  # one that exists stays as it is
        monkeypatch.setenv("STUDIO_MODE", "offline")
        ps.create_private_folder(tmp_path / "locked")  # the container gets in through the folder above
        monkeypatch.setenv("STUDIO_MODE", "standard")
        ps.create_private_folder(tmp_path / "fails")
        assert "fails takes over the access rights" in caplog.text
        rights["above"] = "D:(A;OICI;FA;;;S-1-5-21-7)"  # in the user folder
        ps.create_private_folder(tmp_path / "home")
    ps.create_private_folder(tmp_path / "other system" / "data")
    assert len(made) == 1 and all((tmp_path / name).is_dir() for name in ("there", "locked", "fails", "home", "other system/data"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_a_new_data_folder_on_a_real_windows(tmp_path):
    above, data = tmp_path / "above", tmp_path / "above" / "data"
    ps._winapi().make_folder(str(above), "D:P(A;OICI;FA;;;WD)")
    ps.create_private_folder(data)
    (data / "chats").mkdir()
    (data / "chats" / "a.json").write_text("{}")
    (above / "ordinary").mkdir()
    open_to_all = {name: ps.open_to_all_accounts(above / name) for name in ("ordinary", "data", "data/chats", "data/chats/a.json")}
    assert open_to_all == {"ordinary": True, "data": False, "data/chats": False, "data/chats/a.json": False}
    assert (data / "chats" / "a.json").read_text() == "{}"
    ps.create_private_folder(data)
    with pytest.raises(OSError):
        ps._winapi().make_folder(str(data), "D:P(A;OICI;FA;;;WD)")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_the_access_list_of_a_real_folder():
    assert ps.open_to_all_accounts(Path(os.environ["SystemRoot"])) is True
    assert ps.open_to_all_accounts(Path.home()) is not None


@pytest.mark.parametrize("env, expected", [
    ({"LANG": "de_DE.UTF-8"}, "de_DE.UTF-8"),
    ({"LANG": "en_US.UTF-8", "LC_ALL": "de_AT.UTF-8"}, "de_AT.UTF-8"),
    ({"LANG": "en_US.UTF-8", "LANGUAGE": "de:en"}, "de"),
    ({"LANG": "C.UTF-8", "LANGUAGE": "de"}, None),
    ({}, None),
])
def test_the_language_of_a_linux_computer(monkeypatch, env, expected):
    for name in ("LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    with ps.simulate_os("linux"):
        assert ps.system_language() == expected


def test_the_language_of_a_mac_and_of_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(ps.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.delenv("LC_MESSAGES", raising=False)
    monkeypatch.delenv("LANGUAGE", raising=False)
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    preferences = tmp_path / "Library" / "Preferences"
    preferences.mkdir(parents=True)
    with ps.simulate_os("macos"):
        assert ps.system_language() == "en_US.UTF-8"  # not readable: what the terminal says
        (preferences / ".GlobalPreferences.plist").write_bytes(plistlib.dumps({"AppleLanguages": ["de-DE", "en-DE"]}))
        assert ps.system_language() == "de-DE"
    monkeypatch.setattr(ps, "_winapi", lambda: SimpleNamespace(ui_language=lambda: 0x0C07))
    with ps.simulate_os("windows"):
        assert ps.system_language() == "de_AT"
