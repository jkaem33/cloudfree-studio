"""Linux backend of the security modes, with a /proc folder, a kernel and programs of its own.

What only a real kernel can prove runs in CI: scripts/ci/modes_linux_check.py.
"""

import errno
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

if os.name != "posix":
    pytest.skip("needs POSIX", allow_module_level=True)

from studio_server import guard_linux as guard, platform_support as ps

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import modes_linux as m  # noqa: E402

UID = os.getuid()
GOOD, BAD = b"correct horse battery staple", b"not the right passphrase"


class Proc:
    """A small /proc. `add` makes a process, `mount` a line in the list of mounts."""

    def __init__(self, folder):
        self.folder = folder
        (folder / "sys/kernel").mkdir(parents=True)
        (folder / "sys/kernel/overflowuid").write_text("65534\n")
        (folder / "sys/kernel/cap_last_cap").write_text("40\n")
        self.own = self.add(os.getpid(), parent=1)
        (folder / "self").symlink_to(self.own)
        (self.own / "mountinfo").write_text("22 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw\n")
        self.locked()

    def add(self, pid, parent=1, session=0, uid=UID, state="S", exe="/usr/bin/x", cmdline=("x",), network="1", name="a) (b"):
        folder = self.folder / str(pid)
        for part in ("fd", "ns", "net"):
            (folder / part).mkdir(parents=True)
        (folder / "stat").write_text(f"{pid} ({name}) {state} {parent} {pid} {session} 0 -1 4194304\n")
        (folder / "status").write_text(f"Name:\tx\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
        (folder / "cmdline").write_bytes(b"\0".join(os.fsencode(str(c)) for c in cmdline) + b"\0")
        (folder / "maps").write_text("")
        (folder / "exe").symlink_to(exe)
        (folder / "cwd").symlink_to("/")
        (folder / "root").symlink_to("/")
        (folder / "ns/net").symlink_to(f"net:[{network}]")
        for table in ("tcp", "tcp6", "udp", "udp6"):
            (folder / "net" / table).write_text("  sl  local_address rem_address   st\n")
        return folder

    def locked(self, inside=UID, outside=UID, count=1, privs="1", caps="0"):
        (self.own / "uid_map").write_text(f"{inside:>10} {outside:>10} {count:>10}\n")
        rows = "".join(f"Cap{k}:\t{int(caps, 16):016x}\n" for k in ("Inh", "Prm", "Eff", "Bnd", "Amb"))
        (self.own / "status").write_text(f"Name:\tx\nUid:\t{UID}\t{UID}\t{UID}\t{UID}\nNoNewPrivs:\t{privs}\n{rows}")

    def free(self):
        self.locked(0, 0, 4294967295, privs="0")

    def mount(self, point, kind="fuse.gocryptfs", source="x", options="rw,nosuid,nodev,relatime", extra=f"user_id={UID},group_id=1"):
        def octal(text):
            return "".join(f"\\{ord(c):03o}" if c in " \t\n\\" else c for c in str(text))

        with (self.own / "mountinfo").open("a") as stream:
            stream.write(f"90 22 0:50 / {octal(point)} {options} shared:9 - {kind} {octal(source)} rw,{extra}\n")

    def socket(self, pid, table, local, peer, inode, fd=None, tables=None):
        def pack(endpoint):
            family = socket.AF_INET6 if ":" in endpoint[0] else socket.AF_INET
            raw = socket.inet_pton(family, endpoint[0])
            words = [int.from_bytes(raw[i:i + 4], sys.byteorder) for i in range(0, len(raw), 4)]
            return "".join(f"{w:08X}" for w in words) + f":{endpoint[1]:04X}"

        row = f"   0: {pack(local)} {pack(peer)} 01 00000000:00000000 00:00000000 00000000  1000        0 {inode} 1 0\n"
        for owner in tables or (pid,):
            with (self.folder / str(owner) / "net" / table).open("a") as stream:
                stream.write(row)
        if fd:
            (self.folder / str(pid) / "fd" / str(fd)).symlink_to(f"socket:[{inode}]")


@pytest.fixture
def proc(tmp_path, monkeypatch):
    folder = tmp_path / "proc"
    folder.mkdir()
    monkeypatch.setattr(guard, "PROC", folder)
    return Proc(folder)


# ---- the lock: every failed step ends without the app ------------------------------------
class Kernel:
    """Records what `isolate` asks for, in order. `broken` names the step that fails."""

    def __init__(self, proc, monkeypatch, broken=None):
        self.steps, self.broken, self.proc = [], broken, proc
        proc.free()
        (proc.own / "ns/user").symlink_to("user:[1]")
        monkeypatch.setattr(os, "unshare", self.unshare, raising=False)
        monkeypatch.setattr(m, "write_once", lambda path, text: self.step(Path(path).name, text.strip()))
        monkeypatch.setattr(m, "mount", lambda source, target, kind, flags, data: self.step("mount", (str(target), flags)))
        home = proc.folder.parent / "home"
        monkeypatch.setattr(m, "root", lambda: home / "supervisor")
        monkeypatch.setattr(m, "place_of", lambda name: Path(name.format(uid=UID, home=home, config=home / ".config")))
        monkeypatch.delenv("APPIMAGE", raising=False)
        monkeypatch.setattr(m, "loopback_up", lambda: self.step("lo"))
        monkeypatch.setattr(m, "prctl", self.prctl)
        monkeypatch.setattr(m, "libc", lambda: SimpleNamespace(capset=self.capset))
        monkeypatch.setattr(guard, "own_network", lambda: self.broken != "owner")
        monkeypatch.setattr(guard, "interfaces_up", lambda: ["lo", "eth0"] if self.broken == "interface" else ["lo"])
        monkeypatch.setattr(m, "HIDDEN", ())

    def step(self, name, detail=""):
        self.steps.append((name, detail))
        if name == self.broken:
            raise PermissionError(errno.EPERM, name)
        return 0

    def unshare(self, flags):
        self.step("unshare", flags)
        if self.broken != "same":
            (self.proc.own / "ns/net").unlink()
            (self.proc.own / "ns/net").symlink_to("net:[2]")

    def prctl(self, option, *values):
        return self.step("nnp" if option == m.PR_SET_NO_NEW_PRIVS else "bounding" if option == m.PR_CAPBSET_DROP else "ambient", values)

    def capset(self, header, data):
        self.step("capset", (header, data))
        self.proc.locked(caps="200000" if self.broken == "capabilities" else "0")
        return 0


class Started(BaseException):
    pass


def run_enter(monkeypatch, command=("/opt/app", "x")):
    """The exit code of `enter`, or what it would have started."""
    calls = []

    def execve(path, arguments, env):
        calls.append((path, list(arguments), env))
        raise Started

    def leave(code):
        raise SystemExit(code)

    monkeypatch.setattr(os, "execve", execve)
    monkeypatch.setattr(os, "_exit", leave)
    monkeypatch.setattr(os, "closerange", lambda *_: calls.append("closed"))
    monkeypatch.setattr(m.resource, "setrlimit", lambda *a: calls.append(a))
    with pytest.raises(SystemExit) as end:
        m.enter(list(command))
    return end.value.code, calls


def test_the_lock_is_built_in_this_order(proc, monkeypatch):
    kernel = Kernel(proc, monkeypatch)
    m.isolate()
    names = [name for name, _ in kernel.steps]
    assert names == ["unshare", "setgroups", "uid_map", "gid_map", *["mount"] * 6, "lo", *["bounding"] * 41, "ambient", "capset", "nnp"]
    steps = dict(kernel.steps)
    assert steps["unshare"] == 0x10000000 | 0x40000000 | 0x00020000
    assert steps["setgroups"] == "deny"
    assert steps["uid_map"] == f"{UID} {UID} 1" and steps["gid_map"] == f"{os.getgid()} {os.getgid()} 1"
    assert steps["capset"] == (struct.pack("Ii", 0x20080522, 0), bytes(24))
    assert steps["nnp"] == (1,)


@pytest.mark.parametrize("broken", ["unshare", "setgroups", "uid_map", "gid_map", "mount", "lo", "bounding", "ambient", "capset", "nnp",
                                    "same", "owner", "interface", "capabilities"])
def test_a_failed_step_never_starts_the_app(proc, monkeypatch, capsys, tmp_path, broken):
    Kernel(proc, monkeypatch, broken)
    monkeypatch.setattr(m, "HIDDEN", (str(tmp_path),))
    code, calls = run_enter(monkeypatch)
    assert code == m.LOCK_FAILED
    assert calls == []
    out, err = capsys.readouterr()
    assert out == "" and "Network lock not possible" in err  # stdout is the channel for `switch:`


def test_enter_starts_the_app_without_ways_out(proc, monkeypatch):
    Kernel(proc, monkeypatch)
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/agent")
    monkeypatch.setenv("LD_PRELOAD", "/x.so")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1/bus")
    monkeypatch.setenv("STUDIO_MODE", "offline")
    _, calls = run_enter(monkeypatch)
    limit, closed, (path, arguments, env) = calls
    assert (path, arguments) == ("/opt/app", ["/opt/app", "x"]) and closed == "closed"
    assert limit[0] == m.resource.RLIMIT_CORE and limit[1] in ((1, 1), (0, 0))
    assert "SSH_AUTH_SOCK" not in env and "LD_PRELOAD" not in env
    assert env["STUDIO_MODE"] == "offline" and "DBUS_SESSION_BUS_ADDRESS" in env  # the window needs the bus


def test_an_appimage_starts_in_its_own_folder(proc, monkeypatch, tmp_path):
    Kernel(proc, monkeypatch)
    (tmp_path / "usr/bin").mkdir(parents=True)
    places = []
    monkeypatch.setattr(os, "chdir", lambda p: places.append(Path(p)))
    monkeypatch.setenv("APPDIR", str(tmp_path))
    run_enter(monkeypatch, [str(tmp_path / "usr/bin/app")])
    run_enter(monkeypatch, ["/somewhere/else"])
    assert places == [tmp_path / "usr"]


def test_name_services_and_container_sockets_are_hidden(proc, monkeypatch, tmp_path):
    folder, file = tmp_path / "resolve", tmp_path / "docker.sock"
    folder.mkdir()
    file.touch()
    calls = []
    monkeypatch.setattr(m, "HIDDEN", (str(folder), str(file), str(tmp_path / "missing")))
    monkeypatch.setattr(m, "mount", lambda *a: calls.append(a))
    m.hide_services()
    assert calls == [("tmpfs", folder.resolve(), "tmpfs", 15, "size=4k,mode=0555"), ("/dev/null", file.resolve(), None, 4096, None)]


def test_start_files_and_the_folder_of_the_supervisor_are_read_only(proc, monkeypatch):
    kernel = Kernel(proc, monkeypatch)
    home = m.root().parent
    home.mkdir()
    (home / ".bashrc").touch()
    (home / "Studio.AppImage").touch()
    monkeypatch.setenv("APPIMAGE", str(home / "Studio.AppImage"))
    m.protect_files()
    places = [home / name for name in ("supervisor", ".config/autostart", ".config/systemd/user", ".bashrc", "Studio.AppImage")]
    mounts = [detail for _, detail in kernel.steps]
    assert [target for target, _ in mounts] == [str(p.resolve()) for p in places for _ in range(2)]
    assert {flags for _, flags in mounts[::2]} == {4096 | 16384}  # bind, with the mounts inside: the open workspace
    assert all(flags & (32 | 4096 | 1) == 32 | 4096 | 1 and not flags & 16384 for _, flags in mounts[1::2])


def test_unknown_folders_are_not_made(proc, monkeypatch):
    Kernel(proc, monkeypatch)
    m.protect_files()
    assert sorted(p.name for p in m.root().parent.iterdir()) == [".config", "supervisor"]


def test_places_of_the_person(monkeypatch):
    home = Path(m.pwd.getpwuid(os.getuid()).pw_dir)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert m.place_of("{config}/autostart") == home / ".config/autostart"
    monkeypatch.setenv("XDG_CONFIG_HOME", "/elsewhere")
    assert m.place_of("{config}/autostart") == Path("/elsewhere/autostart")
    assert m.place_of("{home}/.docker/run/docker.sock") == home / ".docker/run/docker.sock"
    assert m.place_of("/run/user/{uid}/systemd") == Path(f"/run/user/{UID}/systemd")


def test_enter_as_a_real_process_ends_with_the_exit_code(tmp_path):
    """On a Mac there is no `unshare`; on Linux the program does not exist. Either way nothing may start."""
    done = subprocess.run([*m.command(tmp_path / "app", "offline")], capture_output=True, timeout=60)
    assert done.returncode == m.LOCK_FAILED and done.stdout == b"" and b"Network lock not possible" in done.stderr


def test_command(monkeypatch):
    assert m.command("/a b/app", "standard") == ["/a b/app"]
    for mode in ("offline", "enterprise"):
        assert m.command("/a b/app", mode) == [sys.executable, "-IB", str(SCRIPTS / "modes_linux.py"), "enter", "/a b/app"]
    assert m.popen_options() == {"start_new_session": True}


@pytest.mark.parametrize("code,error,detail", [(1, b"x\nNetwork lock not possible: EPERM\n", "EPERM"), (78, b"", "78"), (None, b"", "no")])
def test_prepare_names_a_refused_namespace(monkeypatch, code, error, detail):
    def run(command, **kwargs):
        assert command[3] == "enter"
        if code is None:
            raise OSError("no")
        return SimpleNamespace(returncode=code, stderr=error)

    monkeypatch.setattr(m.subprocess, "run", run)
    for mode in ("offline", "enterprise"):
        with pytest.raises(m.Problem) as caught:
            m.prepare(mode)
        assert caught.value.key == "namespace" and detail in caught.value.detail
    assert m.prepare("standard") is None


def test_prepare_needs_gocryptfs_only_for_enterprise(monkeypatch):
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stderr=b""))
    present = {"gocryptfs", "fusermount"}
    monkeypatch.setattr(m, "tool", lambda *names: next((n for n in names if n in present), None))
    monkeypatch.setattr(m.os, "access", lambda *a: True)
    limits = []
    monkeypatch.setattr(m.resource, "getrlimit", lambda kind: (-1, -1))
    monkeypatch.setattr(m.resource, "setrlimit", lambda *a: limits.append(a))
    m.prepare("offline")
    assert limits == []
    m.prepare("enterprise")
    assert limits == [(m.resource.RLIMIT_CORE, (1, -1))]  # no memory image of the program with the passphrase
    monkeypatch.setattr(m.os, "access", lambda *a: False)
    m.prepare("offline")
    for missing in ("/dev/fuse", "fusermount3", ""):
        with pytest.raises(m.Problem) as caught:
            m.prepare("enterprise")
        assert (caught.value.key, caught.value.detail) == ("gocryptfs", missing)
        present.discard({"/dev/fuse": "fusermount", "fusermount3": "gocryptfs"}.get(missing))


# ---- the proof in the server -------------------------------------------------------------
@pytest.fixture
def sandbox(proc, monkeypatch):
    """check_sandbox with a kernel that refuses. `state` changes one answer at a time."""
    state = SimpleNamespace(codes={}, up=["lo"], network=True, loopback=True, ipv6=True)
    real = socket.socket

    class Probe(real):
        def connect_ex(self, address):
            assert self.gettimeout() == 0
            return state.codes.get((address[0], self.type), errno.ENETUNREACH)

    def make(family=socket.AF_INET, kind=socket.SOCK_STREAM, *rest):
        if family == socket.AF_INET6 and not state.ipv6:
            raise OSError(errno.EAFNOSUPPORT, "no")
        return Probe(family, kind, *rest)

    monkeypatch.setattr(guard.socket, "socket", make)
    monkeypatch.setattr(guard.socket, "create_server", lambda *a: real())
    monkeypatch.setattr(guard.socket, "create_connection", lambda *a, **k: real() if state.loopback else 1 / 0)
    monkeypatch.setattr(guard, "interfaces_up", lambda: state.up)
    monkeypatch.setattr(guard, "own_network", lambda: state.network)
    return state


def test_check_sandbox_passes_in_the_lock(sandbox, monkeypatch):
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "x")
    guard.check_sandbox()
    assert "DISPLAY" not in os.environ and "DBUS_SESSION_BUS_ADDRESS" not in os.environ
    sandbox.ipv6 = False  # a kernel without IPv6 cannot leave over IPv6
    guard.check_sandbox()


@pytest.mark.parametrize("address", ["192.0.2.1", "2001:db8::1"])
@pytest.mark.parametrize("kind", [socket.SOCK_STREAM, socket.SOCK_DGRAM])
@pytest.mark.parametrize("code", [0, errno.EINPROGRESS, errno.ECONNREFUSED, errno.ETIMEDOUT])
def test_check_sandbox_needs_every_refusal(sandbox, address, kind, code):
    sandbox.codes[address, kind] = code
    with pytest.raises(RuntimeError):
        guard.check_sandbox()


def test_check_sandbox_does_not_trust_a_pulled_cable(sandbox, proc):
    """All connections fail, but Studio is not in the lock."""
    proc.free()
    with pytest.raises(RuntimeError, match="outside its own network"):
        guard.check_sandbox()
    proc.locked()
    sandbox.network = False
    with pytest.raises(RuntimeError, match="outside its own network"):
        guard.check_sandbox()


def test_check_sandbox_refuses_rights_and_interfaces(sandbox, proc):
    sandbox.up = ["lo", "tun0"]
    with pytest.raises(RuntimeError, match="interface"):
        guard.check_sandbox()
    sandbox.up = ["lo"]
    for change in ({"privs": "0"}, {"caps": "3000"}):
        proc.locked(**change)
        with pytest.raises(RuntimeError, match="capabilities"):
            guard.check_sandbox()
    proc.locked()
    (proc.own / "status").unlink()
    with pytest.raises(RuntimeError, match="cannot be checked"):
        guard.check_sandbox()


# ---- mounts ------------------------------------------------------------------------------
def test_encrypted_image(proc, tmp_path):
    home = tmp_path.resolve() / "a b,c" / "mount"
    home.mkdir(parents=True)
    source = home.parent / "Workspace.gocryptfs/data"
    assert not guard.encrypted_image(home)
    proc.mount(home, source=str(source).replace(",", "_"))
    assert guard.encrypted_image(home)
    proc.mount(home, kind="tmpfs", source="tmpfs")  # something else on top of it
    assert not guard.encrypted_image(home)


@pytest.mark.parametrize("change", [{"kind": "fuse.sshfs"}, {"source": "/elsewhere"}, {"extra": f"user_id={UID + 1}"},
                                    {"options": "rw,nodev"}, {"options": "rw,nosuid"}, {"extra": f"user_id={UID},allow_other"}])
def test_encrypted_image_refuses(proc, tmp_path, change):
    home = tmp_path.resolve() / "mount"
    home.mkdir()
    proc.mount(home, **{"source": home.parent / "Workspace.gocryptfs/data", **change})
    assert not guard.encrypted_image(home)


def test_unreadable_mounts_are_an_error(proc):
    (proc.own / "mountinfo").write_text("nonsense\n")
    with pytest.raises(RuntimeError):
        guard.mounts()


@pytest.mark.parametrize("odd", ["\r", "\f", "\x1c", "\x85", "\u2028"])
def test_a_mount_with_an_odd_name_does_not_hide_the_workspace(proc, tmp_path, odd):
    """Every program can mount something in its own folder. That must not keep Studio from closing the workspace."""
    home = tmp_path.resolve() / "mount"
    home.mkdir()
    proc.mount(home, source=home.parent / "Workspace.gocryptfs/data")
    proc.mount(f"/media/a{odd}b", kind="fuse.sshfs", source=f"host:{odd}x")
    found = guard.mounts()
    assert (found[-1].point, found[-1].source) == (f"/media/a{odd}b", f"host:{odd}x")
    assert guard.encrypted_image(home)


# ---- socket audit ------------------------------------------------------------------------
LOCAL, WORLD = ("127.0.0.1", 8886), ("93.184.216.34", 443)


def test_sockets(proc):
    me = os.getpid()
    proc.add(500001, parent=me)
    proc.add(500002, parent=500001)
    proc.add(500003, parent=1)  # its parent has ended, but it is in our network namespace
    proc.add(500004, parent=1, network="7")  # somebody else
    ours = (me, 500001, 500002, 500003)
    proc.socket(me, "tcp", LOCAL, ("0.0.0.0", 0), 11, fd=3, tables=ours)
    proc.socket(me, "tcp", LOCAL, ("127.0.0.1", 50000), 12, fd=4, tables=ours)
    proc.socket(500002, "tcp6", ("::1", 1), ("::1", 2), 13, fd=3, tables=ours)
    proc.socket(500004, "tcp", ("10.0.0.2", 1), WORLD, 14, fd=3)
    assert guard.sockets(me) == (4, [])
    proc.socket(500002, "tcp", ("10.0.0.2", 40000), WORLD, 15, fd=5, tables=ours)
    proc.socket(500003, "udp6", ("::", 5353), ("::", 0), 16, fd=5, tables=ours)
    assert guard.sockets(me) == (4, [{"pid": 500002, "protocol": "TCP"}, {"pid": 500003, "protocol": "UDP"}])


def test_sockets_of_a_child_in_a_namespace_of_its_own(proc):
    proc.add(500001, parent=os.getpid(), network="8")
    proc.socket(500001, "udp", ("10.0.0.2", 40000), ("1.1.1.1", 53), 20, fd=3)
    assert guard.sockets(os.getpid()) == (2, [{"pid": 500001, "protocol": "UDP"}])


def test_a_connection_without_an_owner_counts_in_the_lock_only(proc):
    proc.socket(os.getpid(), "tcp", ("10.0.0.2", 1), WORLD, 0)
    assert guard.sockets(0) == (1, [{"pid": os.getpid(), "protocol": "TCP"}])
    proc.free()  # outside, the same table lists the browser of the person
    assert guard.sockets(0) == (1, [])


def test_sockets_fail_loudly(proc, monkeypatch):
    me = os.getpid()
    (proc.own / "net/udp").write_text("")
    with pytest.raises(RuntimeError):
        guard.sockets(me)
    (proc.own / "net/udp").unlink()
    with pytest.raises((RuntimeError, OSError)):
        guard.sockets(me)
    monkeypatch.setattr(guard, "_network", lambda pid: None)
    with pytest.raises(RuntimeError):
        guard.sockets(me)


def test_a_process_that_ends_during_the_look_is_no_failure(proc):
    child = proc.add(500001, parent=os.getpid(), network="8")
    shutil.rmtree(child / "net")
    proc.add(500002, parent=os.getpid(), state="Z")
    assert guard.sockets(os.getpid()) == (2, [])


def test_a_program_that_hides_its_files_is_still_seen(proc, monkeypatch):
    proc.add(500001, parent=os.getpid())
    real = guard._inodes
    monkeypatch.setattr(guard, "_inodes", lambda pid: real(pid) if pid != 500001 else (_ for _ in ()).throw(PermissionError()))
    assert guard.sockets(os.getpid()) == (2, [])
    proc.socket(500001, "tcp", ("10.0.0.2", 1), WORLD, 30, tables=(os.getpid(),))
    assert guard.sockets(os.getpid()) == (2, [{"pid": os.getpid(), "protocol": "TCP"}])


def test_ipv6_may_be_missing(proc):
    (proc.own / "net/tcp6").unlink()
    (proc.own / "net/udp6").unlink()
    assert guard.sockets(os.getpid()) == (1, [])


# ---- policy file ---------------------------------------------------------------------------
@pytest.fixture
def owner(monkeypatch):
    """Files below the test folder belong to `owner.uid`, everything above to root."""
    state = SimpleNamespace(uid=0, mode=0o755, writable=False, special={})
    real = Path.lstat

    def lstat(self):
        info = real(self)
        uid, mode = state.special.get(self.name, (state.uid, state.mode))
        return SimpleNamespace(st_uid=uid, st_mode=stat.S_IFMT(info.st_mode) | mode)

    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr(m.os, "access", lambda path, mode: state.writable)
    return state


def test_trusted_outside(proc, owner, tmp_path):
    proc.free()
    path = tmp_path.resolve() / "etc" / "policy.json"
    assert m.trusted(path) is False
    path.parent.mkdir()
    path.write_text("{}")
    assert m.trusted(path) is True
    for name in ("policy.json", "etc"):
        for uid, mode in ((UID, 0o644), (65534, 0o644), (0, 0o664), (0, 0o646)):
            owner.special = {name: (uid, mode)}
            with pytest.raises(PermissionError):
                m.trusted(path)
    owner.special = {}
    link = tmp_path.resolve() / "link.json"
    link.symlink_to(path)
    with pytest.raises(PermissionError):
        m.trusted(link)


def test_trusted_accepts_the_overflow_owner_only_in_our_namespace(proc, owner, tmp_path):
    path = tmp_path.resolve() / "policy.json"
    path.write_text("{}")
    owner.uid = 65534
    proc.locked()
    assert m.trusted(path) is True
    owner.writable = True  # an unmapped owner, but this user can change the file
    with pytest.raises(PermissionError):
        m.trusted(path)
    owner.writable = False
    for special in ((UID, 0o644), (65533, 0o644), (65534, 0o664), (65534, 0o646)):
        owner.special = {"policy.json": special}
        with pytest.raises(PermissionError):
            m.trusted(path)
    owner.special = {}
    # The whole system, a container, a map with more users, or another user under our number: not our namespace
    for rows in ((0, 0, 4294967295), (0, UID, 1), (UID, UID, 2), (UID, UID + 1, 1)):
        proc.locked(*rows)
        with pytest.raises(PermissionError):
            m.trusted(path)
    proc.locked()
    with (proc.own / "uid_map").open("a") as stream:
        stream.write("0 100000 65536\n")
    with pytest.raises(PermissionError):
        m.trusted(path)


def test_places(monkeypatch, tmp_path):
    before = m.root()
    assert before.parts[-3:] == (".local", "share", "cloudfree-studio-enterprise") and m.vault() == before / "Workspace.gocryptfs"
    for name in ("XDG_DATA_HOME", "HOME"):  # a terminal with other settings must not find an empty second place
        monkeypatch.setenv(name, str(tmp_path))
    assert m.root() == before
    assert str(m.policy_path()) == "/etc/cloudfree-studio/policy.json"


def test_secure_folder_and_lock(tmp_path):
    folder = m.secure_folder(tmp_path / "a/b")
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    folder.chmod(0o750)
    (tmp_path / "link").symlink_to(tmp_path / "a")
    for wrong in (folder, tmp_path / "link"):
        with pytest.raises(PermissionError):
            m.secure_folder(wrong)
    with m.lock(tmp_path / ".lock"):
        with pytest.raises(BlockingIOError):
            with m.lock(tmp_path / ".lock"):
                pass
    with m.lock(tmp_path / ".lock"):
        pass


def test_to_trash(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_TRASH_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    item = tmp_path / "Old one.gocryptfs"
    (item / "data").mkdir(parents=True)
    with ps.simulate_os("linux"):
        target = m.to_trash(item)
    assert target.parent == tmp_path / "share/Trash/files" and (target / "data").is_dir() and not item.exists()
    note = (tmp_path / "share/Trash/info" / f"{target.name}.trashinfo").read_text()
    assert "Old%20one.gocryptfs" in note and "DeletionDate=" in note
    (tmp_path / "link").symlink_to(target)
    with pytest.raises(PermissionError):
        m.to_trash(tmp_path / "link")


# ---- the encrypted workspace, with a fake gocryptfs ----------------------------------------
FAKE = r'''
import hashlib, json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
proc = open(os.path.join(here, "proc")).read()
args = sys.argv[1:]
with open(os.path.join(here, "calls"), "a") as f:
    f.write(json.dumps([args, sorted(os.environ)]) + "\n")
def broken(name): return os.path.exists(os.path.join(here, name))
def octal(t): return "".join("\\%03o" % ord(c) if c in " \t\n\\" else c for c in t)
info = os.path.join(proc, "self/mountinfo")
if os.path.basename(sys.argv[0]).startswith("gocryptfs"):
    line = sys.stdin.buffer.readline()
    assert line.endswith(b"\n") and sys.stdin.buffer.read() == b""
    key = hashlib.sha256(line[:-1]).hexdigest()
    paths = [a for a in args if not a.startswith("-")]
    conf = os.path.join(paths[0], "gocryptfs.conf")
    if "-init" in args:
        if broken("no-init"):
            open(conf, "w").write("{")
            sys.stderr.write("disk full\n"); sys.exit(24)
        json.dump({"EncryptedKey": key, "ScryptObject": {"N": 1}, "FeatureFlags": ["GCMIV128"]}, open(conf, "w"))
        sys.exit(0)
    if json.load(open(conf))["EncryptedKey"] != key:
        sys.stderr.write("Password incorrect.\n"); sys.exit(12)
    if broken("no-fuse"): sys.exit(19)
    kind = "fuse.other" if broken("wrong-kind") else "fuse.gocryptfs"
    with open(info, "a") as f:
        f.write("91 22 0:51 / %s rw,nosuid,nodev - %s %s rw,user_id=%d\n" % (octal(paths[1]), kind, octal(paths[0]), os.getuid()))
    d = os.path.join(proc, "600001"); os.makedirs(os.path.join(d, "fd"))
    open(d + "/stat", "w").write("600001 (gocryptfs) S 1 1 1 0\n")
    open(d + "/status", "w").write("Uid:\t%d\n" % os.getuid())
    open(d + "/cmdline", "w").write("\0".join(["/usr/bin/gocryptfs", "-fg", *args, ""]))
else:
    lazy = "-z" in args
    if broken("busy") and not lazy: sys.exit(1)
    if broken("stuck"): sys.exit(1)
    rows = open(info).read().splitlines(True)
    open(info, "w").write("".join(r for r in rows if r.split()[4] != octal(args[-1])))
    if not broken("busy") and not broken("daemon-stays"):
        import shutil; shutil.rmtree(os.path.join(proc, "600001"), ignore_errors=True)
'''


@pytest.fixture
def volume(proc, tmp_path, monkeypatch):
    """(vault, folder with the switches of the fake programs)."""
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "proc").write_text(str(proc.folder))
    for name in ("gocryptfs", "fusermount3"):
        (tools / name).write_text(f"#!{sys.executable}\n{FAKE}")
        (tools / name).chmod(0o755)
    monkeypatch.setattr(m, "PATH", str(tools))
    monkeypatch.setattr(m, "root", lambda: tmp_path / "share dir/cloudfree-studio-enterprise")
    monkeypatch.setenv("STUDIO_TOKEN", "x")
    m.secure_folder(m.root())
    killed = []

    def kill(pid, sig):
        killed.append((pid, sig))
        if pid == 600001 and sig == signal.SIGKILL:
            shutil.rmtree(proc.folder / "600001")

    monkeypatch.setattr(m.os, "kill", kill)
    return SimpleNamespace(vault=m.vault(), tools=tools, killed=killed, proc=proc)


def test_create_open_close(volume):
    vault = volume.vault
    assert m.mounted(vault) is None
    point = m.attach(vault, GOOD)
    assert point == m.root().resolve() / "mount" and guard.encrypted_image(point)
    assert m.mounted(vault) == (str(m.cipher(vault)), point) and m.keepers(vault) == [600001]
    assert m.valid(vault) and stat.S_IMODE(vault.stat().st_mode) == 0o700
    assert abs(m.created(vault) - time.time()) < 60
    with pytest.raises(m.Problem) as caught:
        m.attach(vault, GOOD)  # already open
    assert caught.value.key == "folder"
    assert m.detach(vault) and m.mounted(vault) is None and m.keepers(vault) == []
    assert m.detach(vault)  # nothing to do
    assert m.attach(vault, GOOD) == point
    assert sorted(p.name for p in m.root().iterdir()) == ["Workspace.gocryptfs", "mount"]


def run_guardian(volume, words, busy=0.0):
    m.guard_workspace(volume.vault, volume.vault.parent / ".lock", io.BytesIO(words), 0, busy)


def test_the_guardian_closes_after_a_killed_supervisor(volume):
    m.attach(volume.vault, GOOD)
    run_guardian(volume, b"done")
    assert m.mounted(volume.vault)  # a clean end: the supervisor has closed it or will do so
    with m.lock(volume.vault.parent / ".lock"):
        run_guardian(volume, b"")
        assert m.mounted(volume.vault)  # a new supervisor is there and does it
    held = m.lock(volume.vault.parent / ".lock")
    held.__enter__()
    timer = threading.Timer(0.2, held.__exit__, (None, None, None))  # the lock of a killed process is free a moment later
    timer.start()
    run_guardian(volume, b"", busy=20)
    timer.join()
    assert m.mounted(volume.vault) is None and m.keepers(volume.vault) == []


def test_a_signal_while_gocryptfs_starts_leaves_nothing_behind(volume, monkeypatch):
    start = m.gocryptfs

    def interrupted(*arguments, password):
        start(*arguments, password=password)
        if "-init" not in arguments:
            raise SystemExit(143)

    monkeypatch.setattr(m, "gocryptfs", interrupted)
    with pytest.raises(SystemExit):
        m.attach(volume.vault, GOOD)
    assert m.mounted(volume.vault) is None and m.keepers(volume.vault) == []


def test_the_guardian_is_a_process_of_its_own_and_hears_a_clean_end(volume, monkeypatch, tmp_path):
    script = tmp_path / "guard.py"
    heard = tmp_path / "heard"
    script.write_text(f"import os, sys\nos.write(1, b'r')\nopen({str(heard)!r}, 'wb').write(sys.stdin.buffer.read() or b'nothing')\n")
    monkeypatch.setattr(m, "__file__", str(script))
    with m.guardian(volume.vault, tmp_path / ".lock") as closed:
        closed()
    assert heard.read_bytes() == b"done"
    heard.unlink()
    with m.guardian(volume.vault, tmp_path / ".lock"):
        pass
    end = time.monotonic() + 20
    while not (heard.exists() and heard.stat().st_size) and time.monotonic() < end:
        time.sleep(0.02)
    assert heard.read_bytes() == b"nothing"
    script.write_text("raise SystemExit(1)")
    with pytest.raises(m.Problem, match="volume"):
        m.guardian(volume.vault, tmp_path / ".lock").__enter__()


def test_the_real_guardian_starts(tmp_path):
    with m.guardian(tmp_path / "Workspace.gocryptfs", tmp_path / ".lock") as closed:
        closed()


def test_the_passphrase_goes_only_through_standard_input(volume):
    m.attach(volume.vault, GOOD)
    text = (volume.tools / "calls").read_text()
    assert GOOD.decode() not in text and "STUDIO_TOKEN" not in text
    first, second = [json.loads(row)[0] for row in text.splitlines()]
    assert first[:3] == ["-q", "-nosyslog", "-init"]
    assert second[:4] == ["-q", "-nosyslog", "-nodev", "-nosuid"]
    for file in m.root().rglob("*"):
        assert not file.is_file() or GOOD not in file.read_bytes()


def test_wrong_passphrase_and_damage_are_different(volume):
    vault = volume.vault
    m.attach(vault, GOOD)
    m.detach(vault)
    for wrong in (BAD, b"", b"two\nlines", b"x" * 3000):
        with pytest.raises(subprocess.CalledProcessError) as caught:
            m.attach(vault, wrong)
        assert m.wrong_passphrase(caught.value) and caught.value.stderr and m.mounted(vault) is None
    config = m.cipher(vault) / "gocryptfs.conf"
    whole = config.read_text()
    changed = json.loads(whole)
    changed["EncryptedKey"] = "00" + changed["EncryptedKey"][2:]
    names = {**json.loads(whole), "FeatureFlags": ["PlaintextNames"]}
    for damage in (json.dumps(changed), whole[:20], "", "[]", json.dumps(names)):
        config.write_text(damage)
        with pytest.raises(subprocess.CalledProcessError) as caught:
            m.attach(vault, GOOD)
        assert not m.wrong_passphrase(caught.value) and b"gocryptfs.conf" in caught.value.stderr
        assert m.mounted(vault) is None
    config.unlink()
    assert not m.valid(vault)
    with pytest.raises(subprocess.CalledProcessError) as caught:
        m.attach(vault, GOOD)
    assert not m.wrong_passphrase(caught.value)
    config.write_text(whole)
    (vault / m.NOTE).unlink()  # a lost note costs nothing: the date comes from gocryptfs.conf
    day = config.stat().st_mtime
    m.attach(vault, GOOD)
    assert m.note(vault)["created"] == day


def test_a_failed_creation_leaves_nothing_behind(volume):
    (volume.tools / "no-init").touch()
    with pytest.raises(subprocess.CalledProcessError) as caught:
        m.attach(volume.vault, GOOD)
    assert caught.value.returncode == 24 and caught.value.stderr == b"disk full"
    assert [p.name for p in m.root().iterdir()] == ["mount"]


def test_a_mount_that_is_not_encrypted_is_closed_again(volume):
    (volume.tools / "wrong-kind").touch()
    with pytest.raises(m.Problem) as caught:
        m.attach(volume.vault, GOOD)
    assert caught.value.key == "folder"
    (volume.tools / "wrong-kind").unlink()
    (volume.tools / "no-fuse").touch()
    (volume.proc.own / "mountinfo").write_text("22 1 8:1 / / rw - ext4 /dev/sda1 rw\n")
    with pytest.raises(subprocess.CalledProcessError) as error:
        m.attach(volume.vault, GOOD)
    assert not m.wrong_passphrase(error.value) and error.value.stderr == b"gocryptfs 19"


def test_attach_refuses_a_foreign_mount_point(volume, tmp_path):
    point = m.mount_point(volume.vault)
    point.mkdir(mode=0o700)
    (point / "file").touch()
    with pytest.raises(m.Problem):
        m.attach(volume.vault, GOOD)
    (point / "file").unlink()
    point.chmod(0o755)
    with pytest.raises(PermissionError):
        m.attach(volume.vault, GOOD)
    volume.vault.symlink_to(tmp_path)
    with pytest.raises(PermissionError):
        m.attach(volume.vault, GOOD)
    assert not (volume.tools / "calls").exists()


def fast(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(m, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time,
                                                   sleep=lambda s: clock.__setitem__(0, clock[0] + s)))


def test_detach_busy(volume, monkeypatch):
    m.attach(volume.vault, GOOD)
    fast(monkeypatch)
    (volume.tools / "busy").touch()
    assert m.detach(volume.vault) is False
    assert m.mounted(volume.vault) and volume.killed == []  # without `force` nothing is torn away
    assert m.detach(volume.vault, force=True) is True
    assert m.mounted(volume.vault) is None and m.keepers(volume.vault) == []
    assert volume.killed == [(600001, signal.SIGTERM), (600001, signal.SIGKILL)]


def test_detach_is_not_done_while_the_key_is_in_memory(volume, monkeypatch):
    m.attach(volume.vault, GOOD)
    fast(monkeypatch)
    (volume.tools / "daemon-stays").touch()
    assert m.detach(volume.vault) is False and m.mounted(volume.vault) is None
    assert m.detach(volume.vault) is False  # still not
    assert m.detach(volume.vault, force=True) is True


def test_detach_never_claims_success(volume, monkeypatch):
    m.attach(volume.vault, GOOD)
    fast(monkeypatch)
    (volume.tools / "stuck").touch()
    assert m.detach(volume.vault, force=True) is False
    monkeypatch.setattr(m, "tool", lambda *names: None)
    assert m.detach(volume.vault, force=True) is False


def test_copy_keeps_content_and_first_day(volume, tmp_path):
    vault = volume.vault
    m.attach(vault, GOOD)
    m.detach(vault)
    first = 1_700_000_000.0
    m.write_note(vault, **{**m.note(vault), "created": first})
    (m.cipher(vault) / "sub").mkdir()
    (m.cipher(vault) / "sub/file").write_bytes(b"x")
    (m.cipher(vault) / "link").symlink_to("bm9uZQ")
    leftover = socket.socket(socket.AF_UNIX)
    here = os.getcwd()
    os.chdir(m.cipher(vault))  # the path would be too long
    try:
        leftover.bind("broker")
    finally:
        os.chdir(here)
        leftover.close()
    target = tmp_path / "Backup.gocryptfs"
    m.copy(vault, target)
    assert m.fingerprint(target) == m.fingerprint(vault) and m.created(target) == first and m.valid(target)
    assert not (m.cipher(target) / "broker").exists() and os.readlink(m.cipher(target) / "link") == "bm9uZQ"
    assert (m.cipher(target) / "gocryptfs.conf").stat().st_mtime == (m.cipher(vault) / "gocryptfs.conf").stat().st_mtime
    for change in (lambda: (m.cipher(target) / "sub/file").write_bytes(b"y"),
                   lambda: ((m.cipher(target) / "link").unlink(), (m.cipher(target) / "link").symlink_to("other"))):
        before = m.fingerprint(target)
        change()
        assert m.fingerprint(target) != before
    (tmp_path / "link").symlink_to(vault)
    with pytest.raises(PermissionError):
        m.copy(tmp_path / "link", tmp_path / "x")


def test_created_takes_the_earliest_sane_date(volume):
    vault = volume.vault
    m.attach(vault, GOOD)
    config = m.cipher(vault) / "gocryptfs.conf"
    os.utime(config, (1_650_000_000, 1_650_000_000))
    for value in (1_800_000_000_000, None, "x", True, 0, float("nan")):
        m.write_note(vault, created=value)
        assert m.created(vault) == 1_650_000_000
    os.utime(config, (0, 0))  # a file system without dates must not make the workspace expire
    m.write_note(vault, created=1_700_000_000)
    assert m.created(vault) == 1_700_000_000
    (vault / m.NOTE).unlink()
    with pytest.raises(FileNotFoundError):
        m.created(vault)


# ---- processes -------------------------------------------------------------------------------
def test_leftovers(proc, tmp_path):
    mount = tmp_path / "mount"
    studio = str(m.BASE / "runtime/bin/python3.13")
    proc.add(500001, session=77)
    proc.add(500002, session=77, uid=UID + 1)  # another user
    proc.add(500003, session=77, state="Z")
    proc.add(500004, exe=studio)  # Studio, but it does not use the workspace
    busy = proc.add(500005, exe=studio)
    (busy / "fd/9").symlink_to(mount / "a.db")
    editor = proc.add(500006, exe="/usr/bin/editor")  # a program of the person: never ended
    (editor / "fd/9").symlink_to(mount / "a.db")
    proc.add(500007, exe=mount / "engines/llama-server")
    mapped = proc.add(500008, exe=studio)
    (mapped / "maps").write_text(f"7f00-7f01 r-xp 00000000 00:32 5    {mount}/engines/lib a.so\n")
    near = proc.add(500009, exe=studio)
    (near / "fd/9").symlink_to(str(mount) + "-other/a.db")
    assert m.leftovers(77) == [500001]
    assert m.leftovers(None) == []
    assert sorted(m.leftovers(77, mount)) == [500001, 500005, 500007, 500008]


def test_stop_leftovers_goes_from_polite_to_final(proc, monkeypatch):
    proc.add(500001, session=77)
    proc.add(500002, session=77)
    sent = []

    def kill(pid, sig):
        sent.append((pid, sig))
        if pid == 500001 or sig == signal.SIGKILL:
            shutil.rmtree(proc.folder / str(pid))

    monkeypatch.setattr(m.os, "kill", kill)
    fast(monkeypatch)
    m.stop_leftovers(77)
    assert sorted(sent[:2]) == [(500001, signal.SIGINT), (500002, signal.SIGINT)]
    assert sent[2:] == [(500002, signal.SIGTERM), (500002, signal.SIGKILL)]


# ---- system ------------------------------------------------------------------------------------
@pytest.mark.parametrize("answer,expected", [
    ("LockedHint=no\nActive=yes\n", False), ("LockedHint=yes\nActive=yes\n", True), ("Active=no\nLockedHint=no\n", True),
    ("Active=yes\n", None), ("", None), (None, None),
])
def test_locked(monkeypatch, answer, expected):
    asked = []

    def run(*arguments):
        asked.append(arguments)
        return "c2\n" if arguments[0] == "show-user" else answer

    monkeypatch.setattr(m, "loginctl", run)
    monkeypatch.delenv("XDG_SESSION_ID", raising=False)
    assert m.locked() is expected
    assert asked[1][:2] == ("show-session", "c2")
    # The variable can name another session (SSH, tmux): the one with the screen counts
    monkeypatch.setenv("XDG_SESSION_ID", "7")
    asked.clear()
    assert m.locked() is expected and asked[1][1] == "c2"
    # without such a session the variable is all there is
    monkeypatch.setattr(m, "loginctl", lambda *a: "\n" if a[0] == "show-user" else answer if a[1] == "7" else None)
    assert m.locked() is expected


def test_locked_without_logind(monkeypatch):
    monkeypatch.delenv("XDG_SESSION_ID", raising=False)
    monkeypatch.setattr(m, "tool", lambda *names: None)
    assert m.locked() is None and m.idle_seconds() is None and m.authorize() is False


def test_authorize(monkeypatch):
    monkeypatch.setattr(m, "tool", lambda *names: "/usr/bin/pkexec")
    for code, allowed in ((0, True), (126, False), (127, False)):
        monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=code))
        assert m.authorize() is allowed


def test_environment(monkeypatch):
    for name in ("DISPLAY", "GTK_THEME", "https_proxy", "SSH_AUTH_SOCK", "MY_SECRET", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, "x")
    offline = m.environment("offline", "/home/a/studio", "/tmp")
    assert offline["DISPLAY"] == offline["GTK_THEME"] == offline["XDG_DATA_HOME"] == "x" and offline["PATH"] == m.PATH
    assert not {"https_proxy", "SSH_AUTH_SOCK", "MY_SECRET"} & set(offline)
    assert m.environment("standard", "/home/a/studio", "/tmp")["https_proxy"] == "x"
    inside = m.environment("enterprise", "/w/mount", "/w/mount/tmp")
    assert all(inside[f"XDG_{k}_HOME"].startswith("/w/mount/") for k in ("DATA", "STATE", "CACHE"))


# ---- approved downloads ------------------------------------------------------------------------
@pytest.fixture
def short():
    """A folder with a short name: the path of a socket has at most 107 bytes."""
    import tempfile

    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        os.chmod(folder, 0o700)
        yield Path(folder).resolve()


def test_transfer(short):
    (short / ".broker-old").touch()
    address, listener = m.listen(short / "mount")
    assert Path(address).parent == short and not (short / ".broker-old").exists()
    with listener:
        with pytest.raises(TimeoutError):
            listener.accept()
        with guard.broker_connect(address) as channel:
            code = "import sys; d = sys.stdin.buffer.read(); sys.stdout.buffer.write(d * 100000); sys.exit(11)"
            result = []
            with listener.accept() as connection:
                worker = threading.Thread(target=lambda: result.append(
                    m.run_worker([sys.executable, "-c", code], {}, connection, b"job", threading.Event())))
                worker.start()
                got = 0
                while got < 300000:
                    got += len(channel.recv(65536))
                worker.join(10)
            assert result == [11]
            assert channel.recv(1) == b""
    assert not Path(address).exists()
    with pytest.raises(OSError):
        guard.broker_connect(address)


def test_the_supervisor_serves_approved_files_through_this_listener(short, monkeypatch):
    """`serve` in studio_modes.py with the real socket, the worker replaced by a small program."""
    names = runpy.run_path(str(SCRIPTS / "studio_modes.py"), init_globals={"simulated_system": "linux"})
    monkeypatch.setitem(names["serve"].__globals__, "worker_command", lambda: [
        sys.executable, "-c", "import json, sys; sys.stdout.write('%(id)s %(offset)d' % json.load(sys.stdin))"])
    address, listener = m.listen(short / "mount")
    stop, secret, key = threading.Event(), b"s" * 32, "a" * 64
    thread = threading.Thread(target=names["serve"], args=(listener, {key: {"id": "file", "size": 5}}, stop, secret))
    thread.start()

    def ask(word, number):
        with guard.broker_connect(address) as channel:
            channel.settimeout(10)
            channel.sendall(word + key.encode() + number.to_bytes(4, "big"))
            return b"".join(iter(lambda: channel.recv(4096), b""))

    try:
        time.sleep(0.5)  # longer than one wait for a connection
        assert ask(secret, 0) == b"file 0" and ask(secret, names["OUTCOME"]) == b"\0"
        assert ask(b"x" * 32, 0) == b""
    finally:
        stop.set()
        thread.join(5)
        listener.close()
    assert not thread.is_alive()


def test_transfer_stops(short):
    _, listener = m.listen(short / "mount")
    with listener:
        left, right = socket.socketpair()
        stop = threading.Event()
        threading.Timer(0.3, stop.set).start()
        with left, right:
            assert m.run_worker([sys.executable, "-c", "import time; time.sleep(60)"], {}, left, b"", stop) == -signal.SIGKILL
            # A worker that ends before it reads its job is a failed transfer, not a crash of the supervisor
            assert m.run_worker(["/usr/bin/false"], {}, left, b"x" * 1_000_000, threading.Event()) == 1


def test_a_socket_path_that_is_too_long_is_named(tmp_path):
    folder = tmp_path / ("x" * 120)
    folder.mkdir(mode=0o700)
    with pytest.raises(m.Problem) as caught:
        m.listen(folder / "mount")
    assert caught.value.key == "folder"


class Landlock:
    def __init__(self, version, fail=None):
        self.version, self.fail, self.calls = version, fail, []

    def __call__(self, number, *values):
        if number == m.CREATE_RULESET and values[0] is None:
            return self.version
        self.calls.append((number, values))
        if number == self.fail:
            m.ctypes.set_errno(errno.EPERM)
            return -1
        return os.open("/dev/null", os.O_RDONLY) if number == m.CREATE_RULESET else 0


@pytest.fixture
def places(tmp_path, monkeypatch):
    (tmp_path / "ssl").mkdir()
    (tmp_path / "resolve").mkdir()
    (tmp_path / "hosts").touch()
    monkeypatch.setattr(m, "CERTIFICATES", (str(tmp_path / "ssl"),))
    monkeypatch.setattr(m, "RESOLVER", (str(tmp_path / "hosts"), str(tmp_path / "resolve"), str(tmp_path / "missing")))
    monkeypatch.setattr(m, "LIBRARIES", ())
    monkeypatch.setattr(m.os, "O_PATH", os.O_RDONLY, raising=False)


@pytest.mark.parametrize("version,rights,network,scope", [
    (1, 13, 0, 0), (2, 14, 0, 0), (3, 15, 0, 0), (4, 15, 3, 0), (5, 16, 3, 0), (6, 16, 3, 3), (8, 16, 3, 3), (9, 17, 3, 3), (12, 17, 3, 3),
])
def test_landlock_versions(monkeypatch, places, version, rights, network, scope):
    kernel = Landlock(version)
    monkeypatch.setattr(m, "syscall", kernel)
    assert m.landlock() is True
    (_, (attributes, size, _)), *rules, last = kernel.calls
    handled = (1 << rights) - 1
    assert struct.unpack("QQQ", attributes) == (handled, network, scope) and size.value == 24
    assert last[0] == m.RESTRICT_SELF
    files = [struct.unpack("=Qi", v[2])[0] for _, v in rules if v[1] == m.PATH_BENEATH]
    unix = m.RESOLVE_UNIX if version >= 9 else 0
    assert files == [12, 4, 12 | unix, 12]  # a folder, a file (never READ_DIR), the resolver, Python's own library
    ports = [struct.unpack("QQ", v[2]) for _, v in rules if v[1] == m.NET_PORT]
    assert ports == ([(m.CONNECT_TCP, 443), (m.CONNECT_TCP, 53)] if network else [])


def test_landlock_that_refuses_is_an_error(monkeypatch, places):
    for step in (m.CREATE_RULESET, m.ADD_RULE, m.RESTRICT_SELF):
        monkeypatch.setattr(m, "syscall", Landlock(9, step))
        with pytest.raises(OSError):
            m.landlock()
    monkeypatch.setattr(m, "syscall", Landlock(-1))
    assert m.landlock() is False


def test_the_worker_needs_the_minimum(monkeypatch):
    calls = []
    monkeypatch.setattr(m.resource, "setrlimit", lambda limit, value: calls.append((limit, value)))
    monkeypatch.setattr(m, "landlock", lambda: False)  # an old kernel: the minimum still holds
    answers = {m.PR_GET_NO_NEW_PRIVS: 1}
    monkeypatch.setattr(m, "prctl", lambda option, *values: calls.append((option, values)) or answers.get(option, 0))
    m.isolate_worker()
    assert (m.resource.RLIMIT_FSIZE, (0, 0)) in calls and (m.PR_SET_NO_NEW_PRIVS, (1,)) in calls
    answers.clear()
    with pytest.raises(PermissionError):
        m.isolate_worker()
    answers[m.PR_GET_NO_NEW_PRIVS] = 1
    monkeypatch.setattr(m, "landlock", lambda: (_ for _ in ()).throw(OSError("no")))
    with pytest.raises(OSError):
        m.isolate_worker()


# ---- packaging -----------------------------------------------------------------------------------
def test_the_profile_admits_only_the_interpreter_of_the_deb():
    folder = SCRIPTS.parent / "desktop"
    text = (folder / "linux/cloudfree-studio.apparmor").read_text(encoding="ascii")
    product = json.loads((folder / "src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["productName"]
    rules = [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    head, = [line for line in rules if line.startswith("profile ")]
    assert f'"/usr/lib/{product}/Studio/runtime/bin/python3.13"' in head and "*" not in head
    assert head.endswith("flags=(unconfined) {") and "userns," in rules


def test_the_ci_script_refuses_to_run_here():
    if sys.platform.startswith("linux"):
        pytest.skip("CI runs it for real")
    done = subprocess.run([sys.executable, str(SCRIPTS / "ci/modes_linux_check.py")], capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and "Linux only" in done.stderr


def test_ways_around_the_network_lock_are_covered():
    assert {"/run/systemd/resolve", "/run/dbus", "/run/user/{uid}/systemd", "/run/docker.sock"} <= set(m.HIDDEN)
    assert {"XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"} <= set(guard.WINDOW_ONLY)
    assert "/var/lib/ca-certificates" in m.CERTIFICATES
