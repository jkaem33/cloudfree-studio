"""Windows backend of the security modes, with a Windows of its own: pipes, processes and access lists in memory.

What only a real Windows can prove runs in CI: scripts/ci/modes_windows_check.py.
"""

import contextlib
import ctypes
import http.client
import http.server
import io as io_module
import json
import os
from pathlib import Path
import re
import runpy
import socket
import struct
import subprocess
import sys
import threading
import time
from types import ModuleType, SimpleNamespace

import pytest

from studio_server import guard_windows as guard
from studio_server import peer

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import modes_windows as m  # noqa: E402

USER = "S-1-5-21-1-2-3-1001"
OTHER = "S-1-5-21-1-2-3-1002"
USERS = "S-1-5-32-545"
BOX = "S-1-15-2-1-2-3-4-5-6-7"  # the Enterprise container
CREATOR = "S-1-3-0"
FULL = 0x1F01FF
SCRIPT = (SCRIPTS / "enterprise-setup.ps1").read_text(encoding="ascii")


def win_error(code):
    return guard.failure("call", code)


# ---- pipes in memory: what `_winapi` does, with overlapped reads and writes --------------------
class End:
    def __init__(self):
        self.data, self.peer, self.closed, self.name = bytearray(), None, False, None


class Operation:
    def __init__(self, io, advance):
        self.io, self.advance, self.code, self.count, self.data = io, advance, None, 0, b""
        self.event = io.handle(self)

    def ready(self):
        if self.code is None:
            self.advance(self)
        return self.code is not None

    def cancel(self):
        with self.io.changed:
            if not self.ready():
                self.code = guard.ERROR_OPERATION_ABORTED
            self.io.changed.notify_all()

    def GetOverlappedResult(self, wait):
        with self.io.changed:
            assert wait and self.io.changed.wait_for(self.ready, 20)
        if self.code not in (0, guard.ERROR_OPERATION_ABORTED):
            raise win_error(self.code)
        return self.count, self.code

    def getbuffer(self):
        return self.data


class Flag:
    def __init__(self):
        self.on = False

    def ready(self):
        return self.on


class FakeIo:
    LIMIT = 65536

    def __init__(self):
        self.changed, self.handles, self.next = threading.Condition(threading.RLock()), {}, 100
        self.opened = []

    def handle(self, item):
        with self.changed:
            self.next += 4
            self.handles[self.next] = item
            return self.next

    def CreateEventW(self, _security, manual, initial, _name):
        assert manual and not initial
        return self.handle(Flag())

    def SetEvent(self, handle):
        with self.changed:
            self.handles[handle].on = True
            self.changed.notify_all()

    def CloseHandle(self, handle):
        with self.changed:
            item = self.handles.pop(handle)
            if isinstance(item, End):
                item.closed = True
            self.changed.notify_all()

    def WaitForMultipleObjects(self, handles, wait_all, milliseconds):
        assert not wait_all
        items = [self.handles[h] for h in handles]
        with self.changed:
            seconds = None if milliseconds == guard.INFINITE else milliseconds / 1000
            self.changed.wait_for(lambda: any(i.ready() for i in items), seconds)
            return next((n for n, i in enumerate(items) if i.ready()), guard.WAIT_TIMEOUT)

    def CreateNamedPipe(self, name, *_rest):
        end = End()
        end.name = name
        return self.handle(end)

    def CreateFile(self, name, access, share, security, disposition, flags, template):
        self.opened.append((name, access, flags))
        with self.changed:
            found = [e for e in self.handles.values() if isinstance(e, End) and e.name == name]
            if not found:
                raise win_error(guard.ERROR_FILE_NOT_FOUND)
            free = next((e for e in found if e.peer is None), None)
            if free is None:
                raise win_error(guard.ERROR_PIPE_BUSY)
            mine = End()
            mine.peer, free.peer = free, mine
            self.changed.notify_all()
            return self.handle(mine)

    def _start(self, operation):
        with self.changed:
            if not operation.ready():
                return operation, guard.ERROR_IO_PENDING
            self.changed.notify_all()
        if operation.code:
            raise win_error(operation.code)
        return operation, 0

    def ConnectNamedPipe(self, handle, overlapped):
        end = self.handles[handle]

        def advance(op):
            op.code = 0 if end.peer else None

        operation = Operation(self, advance)
        operation.ready()
        return operation

    def ReadFile(self, handle, size, overlapped):
        end = self.handles[handle]

        def advance(op):
            if end.data:
                op.data = bytes(end.data[:size])
                del end.data[:size]
                op.count, op.code = len(op.data), 0
                self.changed.notify_all()
            elif end.peer.closed:
                op.code = guard.ERROR_BROKEN_PIPE

        return self._start(Operation(self, advance))

    def WriteFile(self, handle, data, overlapped):
        peer = self.handles[handle].peer

        def advance(op):
            if peer.closed:
                op.code = guard.ERROR_NO_DATA
                return
            room = self.LIMIT - len(peer.data)
            if room > 0 and op.count < len(data):
                part = data[op.count:op.count + room]
                peer.data += part
                op.count += len(part)
                self.changed.notify_all()
            if op.count == len(data):
                op.code = 0

        return self._start(Operation(self, advance))


# ---- a Windows with one user --------------------------------------------------------------------
class FakeHost:
    def __init__(self, folder):
        self.folder, self.calls, self.lists, self.tasks = folder, [], {}, []
        self.found, self.images, self.times, self.boxes, self.ended = [], {}, {}, {}, []
        self.elevated, self.busy, self.volumes, self.open, self.client = [0], set(), {}, set(), BOX
        self.named_edition, self.start_child, self.state_after = "Professional", None, None
        self.dialog, self.now = None, (0, 1)
        self.own, self.looked = True, []  # whose program connects to the port of the window
        (folder / "Local").mkdir()
        (folder / "ProgramData").mkdir()
        self.lists[folder / "ProgramData"] = m.Security(m.SYSTEM, [
            m.Ace(0, 3, FULL, m.SYSTEM), m.Ace(0, 3, FULL, m.ADMINS), m.Ace(0, 11, 0x10000000, CREATOR),
            m.Ace(0, 3, 0x1200A9, USERS), m.Ace(0, 2, 0x116, USERS)])  # what Windows really has there

    def known_folder(self, name):
        return self.folder / {m.LOCAL_APP_DATA: "Local", m.PROGRAM_DATA: "ProgramData"}[name]

    def system(self, name):
        return str(self.folder / "Windows/System32" / name.replace("\\", "/"))

    def edition(self):
        return self.named_edition

    def user_sid(self):
        return USER

    def container_sid(self, name):
        return {"Cloudfree.Studio.Enterprise": BOX}.get(name, BOX[:-1] + str(len(name)))

    def security(self, path):
        path = Path(path)
        if path in self.lists:
            return self.lists[path]
        if not path.is_relative_to(self.folder) or path == self.folder:
            return m.Security(m.SYSTEM, [m.Ace(0, 3, 0x1200A9, USERS)])
        return self.security(path.parent)

    def grant(self, path, sid, mask):
        self.calls.append(("grant", Path(path), sid, mask))
        old = self.security(path)
        self.lists[Path(path)] = m.Security(old.owner, [*old.aces, m.Ace(0, 3, mask, sid)])

    def make_folder(self, path, sddl):
        self.calls.append(("folder", Path(path), sddl))
        if Path(path).exists():
            return False
        Path(path).mkdir()
        self.lists[Path(path)] = m.Security(m.ADMINS, [m.Ace(0, 3, FULL, sid) for sid in (USER, m.SYSTEM, m.ADMINS)])
        return True

    def in_use(self, path):
        return Path(path) in self.busy

    def set_created(self, path, moment):
        self.calls.append(("created", Path(path), moment))

    def drive(self, letter):
        return self.folder / f"{letter}-drive"

    def volume(self, mount):
        return self.volumes.get(Path(mount))

    def readable(self, mount):
        return Path(mount) in self.open

    def run(self, name, *arguments):
        self.calls.append(("run", name, *arguments))
        if name == "schtasks.exe":
            return self.task(arguments[-1].rsplit("\\", 1)[1].split("-", 1)[0])
        raise AssertionError(name)

    def task(self, name):
        return SimpleNamespace(returncode=1, stderr=b"ERROR: The system cannot find the file specified.", stdout=b"")

    def spawn(self, name, *arguments):
        self.calls.append(("spawn", name, *arguments))
        return self.dialog

    def elevate(self, name, parameters="", show=False):
        self.calls.append(("elevate", name, parameters))
        answer = self.elevated.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer() if callable(answer) else answer

    def processes(self):
        return self.found

    def image(self, pid):
        return self.images.get(pid, "")

    def started(self, pid):
        return self.times.get(pid)

    def package_sid(self, pid):
        return self.client if pid == "client" else self.boxes.get(pid)

    def terminate(self, pid):
        self.ended.append(pid)
        self.found = [p for p in self.found if p.pid != pid]

    def create_pipe(self, name, sddl, first):
        self.calls.append(("pipe", name, sddl, first))
        return guard.io().CreateNamedPipe(name)

    def pipe_client(self, handle):
        return "client"

    def session(self):
        if isinstance(self.now, Exception):
            raise self.now
        return self.now

    def idle_ticks(self):
        return 61_500

    def start(self, command, env, cwd, container, capabilities, stdin, stdout, stderr):
        self.calls.append(("start", container, tuple(capabilities)))
        return self.start_child(command, env, stdin, stdout)


@pytest.fixture
def io(monkeypatch):
    fake = FakeIo()
    monkeypatch.setattr(guard, "io", lambda: fake)
    return fake


@pytest.fixture
def windows(monkeypatch, tmp_path, io):
    home = tmp_path / "Users/jo"
    home.mkdir(parents=True)
    fake = FakeHost(tmp_path)
    monkeypatch.setattr(m, "host", lambda: fake)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(m, "programs", lambda: [tmp_path / "Studio"])
    monkeypatch.setattr(m, "GRACE", 0.1)
    monkeypatch.setattr(guard, "_proved", False)
    monkeypatch.setattr(guard, "own_client", lambda api, *who: api.looked.append(who) or api.own)
    (tmp_path / "Studio").mkdir()
    return fake


def names(host, kind):
    return [call for call in host.calls if call[0] == kind]


# ---- the ctypes layer ----------------------------------------------------------------------------
SIZES = {  # x64, from the headers of the Windows SDK
    guard.SID_AND_ATTRIBUTES: 16, guard.PROCESSENTRY32W: 568, m.SECURITY_ATTRIBUTES: 24, m.SECURITY_CAPABILITIES: 24,
    m.STARTUPINFOEXW: 112, m.PROCESS_INFORMATION: 24, m.JOB_BASIC: 64, m.JOB_EXTENDED: 144, m.TRUSTEE_W: 32,
    m.EXPLICIT_ACCESS_W: 48, m.SHELLEXECUTEINFOW: 112, m.LASTINPUTINFO: 8,
}


@pytest.mark.parametrize("structure,size", SIZES.items(), ids=lambda x: getattr(x, "__name__", ""))
def test_structures(structure, size):
    assert ctypes.sizeof(structure) == size


def test_offsets():
    assert m.STARTUPINFOEXW.dwFlags.offset == 60 and m.STARTUPINFOEXW.hStdInput.offset == 80
    assert m.STARTUPINFOEXW.lpAttributeList.offset == 104
    assert m.JOB_BASIC.LimitFlags.offset == 16 and m.JOB_EXTENDED.ProcessMemoryLimit.offset == 112
    assert m.SHELLEXECUTEINFOW.hProcess.offset == 104 and m.EXPLICIT_ACCESS_W.Trustee.offset == 16
    assert guard.PROCESSENTRY32W.th32ParentProcessID.offset == 32 and guard.PROCESSENTRY32W.szExeFile.offset == 44
    assert m.WTSINFOEXW.Data.offset == 8 and m.WTSINFOEX_LEVEL1_W.SessionFlags.offset == 8
    assert m.WTSINFOEX_LEVEL1_W.LogonTime.offset == 160
    assert (guard.TCP4_ROW.size, guard.TCP6_ROW.size, guard.UDP4_ROW.size, guard.UDP6_ROW.size) == (24, 56, 12, 28)


class Library:
    """Functions of one DLL. Each accepts every call; `answers` replaces some."""

    def __init__(self, answers, log, name):
        self.answers, self.log, self.name = answers, log, name

    def __getattr__(self, name):
        def call(*arguments):
            self.log.append(name)
            answer = self.answers.get(name, 1)
            return answer(*arguments) if callable(answer) else answer

        setattr(self, name, call)
        return call


def layer(kind, answers=None, error=0):
    log, libraries = [], {}

    def load(name):
        libraries[name] = Library(answers or {}, log, name)
        return libraries[name]

    api = kind(load)
    api.log, api.error = log, lambda: error
    return api, libraries


@pytest.mark.parametrize("kind", [guard.Win32, m.Host])
def test_every_call_has_a_complete_prototype(kind):
    _, libraries = layer(kind)
    for library, functions in kind.prototypes.items():
        for name, (result, *arguments) in functions.items():
            call = getattr(libraries[library], name)
            assert call.restype is result and call.argtypes == arguments
    source = (SCRIPTS / "modes_windows.py").read_text() + Path(guard.__file__).read_text()
    used = set(re.findall(r"(?:kernel32|kernel|advapi32|userenv|wtsapi32|user32|shell32|ole32|iphlpapi)\.([A-Z]\w+)", source))
    assert used <= {name for functions in m.HOST_PROTOTYPES.values() for name in functions}


def test_pointers_are_never_cut_to_32_bits():
    for functions in m.HOST_PROTOTYPES.values():
        for name in ("GetCurrentProcess", "OpenProcess", "CreateToolhelp32Snapshot", "CreateJobObjectW", "CreateFileW", "LocalFree"):
            if name in functions:
                assert ctypes.sizeof(functions[name][0]) == 8


def table(row, *entries):
    return struct.pack("<I", len(entries)) + b"".join(row.pack(*e) for e in entries)


V4 = {"loop": bytes([127, 0, 0, 1]), "any": bytes(4), "out": bytes([1, 2, 3, 4]), "lan": bytes([192, 168, 1, 5])}
V6 = {"loop": bytes(15) + b"\1", "any": bytes(16), "out": bytes.fromhex("20010db8") + bytes(12),
      "mapped": bytes(10) + b"\xff\xff" + V4["loop"]}


def test_connections_are_read_from_the_tables():
    tables = {
        ("tcp", 2): table(guard.TCP4_ROW, (5, V4["lan"], 1, V4["out"], 443, 7), (2, V4["loop"], 1, V4["any"], 0, 8)),
        ("tcp", 23): table(guard.TCP6_ROW, (V6["any"], 0, 1, V6["any"], 0, 0, 2, 9), (V6["mapped"], 0, 1, V6["mapped"], 0, 1, 5, 10)),
        ("udp", 2): table(guard.UDP4_ROW, (V4["any"], 53, 11), (V4["loop"], 53, 12)),
        ("udp", 23): table(guard.UDP6_ROW, (V6["out"], 0, 53, 13), (V6["loop"], 0, 53, 14)),
    }
    small = []

    def answer(which, kind):
        def call(buffer, size, _order, family, got, _reserved):
            assert got == kind
            data = tables[which, family]
            if not small:  # the first call: the table grew
                small.append(1)
                size._obj.value = 20000
                return guard.ERROR_INSUFFICIENT_BUFFER
            buffer[:len(data)] = data
            return 0
        return call

    api, _ = layer(guard.Win32, {"GetExtendedTcpTable": answer("tcp", 5), "GetExtendedUdpTable": answer("udp", 1)})
    found = api.connections()
    assert [s.pid for s in found] == [7, 8, 9, 10, 11, 12, 13, 14]
    assert [s.pid for s in found if guard.leaves(s)] == [7, 9, 11, 13]


def port_field(number):
    """As in the tables: network order in the first two bytes, and Windows promises nothing about the other two."""
    return int.from_bytes(number.to_bytes(2, "big") + b"\xaa\xbb", "little")


REAL_OWN_CLIENT = guard.own_client  # the fixture `windows` replaces it


@pytest.mark.parametrize("row,answer", [
    ((5, V4["loop"], 50000, V4["loop"], 8790, 77), True),
    ((7, V4["loop"], 50000, V4["loop"], 8790, 77), True),  # it has said that it is done and waits for the answer
    ((5, V4["loop"], 50000, V4["loop"], 8790, 78), False),
    ((11, V4["loop"], 50000, V4["loop"], 8790, 0), False),  # it has left
    ((5, V4["loop"], 50001, V4["loop"], 8790, 77), False),
    ((5, V4["loop"], 50000, V4["loop"], 443, 77), False),
    ((5, V4["lan"], 50000, V4["loop"], 8790, 77), False),
])
def test_whose_program_connects(row, answer):
    state, local, port, remote, remote_port, pid = row
    me = (2, V4["loop"], port_field(8790), V4["any"], 0, os.getpid())
    tables = {2: table(guard.TCP4_ROW, me, (state, local, port_field(port), remote, port_field(remote_port), pid)), 23: table(guard.TCP6_ROW)}

    def read(buffer, _size, _order, family, _kind, _reserved):
        buffer[:len(tables[family])] = tables[family]
        return 0

    api, _ = layer(guard.Win32, {"GetExtendedTcpTable": read})
    api.own_account = lambda pid: pid == 77
    client = (guard.address(V4["loop"]), 50000)
    assert REAL_OWN_CLIENT(api, *client, 8790) is answer
    # The list does not show our own port: it says nothing about the client either
    assert REAL_OWN_CLIENT(api, *client, 8791) is None
    # The same over ::1
    tables[2] = table(guard.TCP4_ROW)
    tables[23] = table(guard.TCP6_ROW, (V6["loop"], 0, port_field(8790), V6["any"], 0, 0, 2, os.getpid()),
                       (V6["loop"], 0, port_field(port), V6["loop"], 0, port_field(remote_port), state, pid))
    assert REAL_OWN_CLIENT(api, guard.address(V6["loop"]), 50000, 8790) is (answer or local == V4["lan"])


def test_a_process_that_can_be_opened_is_not_ours_yet():
    """The owner of a process decides who may open it. Only the account in its token counts."""
    accounts, texts = {-1: USER, 7: USER, 8: OTHER, 9: None}, []

    def open_token(process, access, out):
        assert access == guard.TOKEN_QUERY
        out._obj.value = 1000 + ctypes.c_int64(process or 0).value
        return accounts[out._obj.value - 1000] is not None

    def information(token, kind, buffer, _size, needed):
        assert kind == guard.TOKEN_USER
        needed._obj.value = 16
        if buffer is None:
            return 0
        guard.PTR.from_buffer(buffer).value = token.value
        return 1

    def text(sid, out):
        texts.append(ctypes.create_unicode_buffer(accounts[sid - 1000]))
        out._obj.value = ctypes.addressof(texts[-1])
        return 1

    api, _ = layer(guard.Win32, {
        "GetCurrentProcess": -1, "OpenProcess": lambda access, _inherit, pid: pid if pid in accounts and access == 0x1000 else 0,
        "OpenProcessToken": open_token, "GetTokenInformation": information, "ConvertSidToStringSidW": text}, error=5)
    assert api.user_sid() == USER
    assert [pid for pid in (0, 7, 8, 9, 10) if api.own_account(pid)] == [7]
    assert api.log.count("CloseHandle") == 1 + 3 + 3 + 1  # every process and every token that was opened


def test_a_cut_table_or_an_error_is_not_an_empty_list():
    with pytest.raises(RuntimeError):
        guard.rows(struct.pack("<I", 9) + bytes(24), guard.TCP4_ROW)
    api, _ = layer(guard.Win32, {"GetExtendedTcpTable": 87, "GetExtendedUdpTable": 87})
    with pytest.raises(OSError):
        api.connections()


def test_process_list():
    entries = [(4, 0, "System"), (10, 4, "a.exe")]

    def fill(_snapshot, entry):
        if not entries:
            return 0
        entry._obj.th32ProcessID, entry._obj.th32ParentProcessID, name = entries.pop(0)
        raw = name.encode("utf-16-le") + b"\0\0"
        ctypes.memmove(ctypes.addressof(entry._obj) + 44, raw, len(raw))
        return 1

    api, _ = layer(guard.Win32, {"Process32FirstW": fill, "Process32NextW": fill}, error=18)
    assert api.processes() == [(4, 0, "System"), (10, 4, "a.exe")]
    api, _ = layer(guard.Win32, {"CreateToolhelp32Snapshot": guard.INVALID_HANDLE}, error=5)
    with pytest.raises(PermissionError):
        api.processes()


def test_job_list_grows():
    def query(_job, kind, buffer, size, _need):
        assert kind == 3
        pids = list(range(1000, 1300))
        room = size // 8 - 1
        struct.pack_into("<II", buffer, 0, len(pids), min(room, len(pids)))
        for n, pid in enumerate(pids[:room]):
            buffer[n + 1] = pid
        return int(room >= len(pids))

    api, _ = layer(guard.Win32, {"QueryInformationJobObject": query}, error=234)
    assert api.job_processes() == list(range(1000, 1300))


def test_errors_carry_the_number_of_windows():
    assert win_error(5).winerror == 5 and isinstance(win_error(5), PermissionError)
    assert win_error(231).winerror == 231


# ---- starting a program in the container -----------------------------------------------------------
class Kernel:
    """Enough of Windows for `Host.start`."""

    def __init__(self, monkeypatch, token=None):
        self.log, self.fail, self.token = [], None, token or guard.Token(True, BOX, [])
        monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(get_osfhandle=lambda fd: fd + 1000))
        monkeypatch.setattr(os, "get_handle_inheritable", lambda h: False, raising=False)
        monkeypatch.setattr(os, "set_handle_inheritable", lambda h, on: self.log.append(("inherit", h, on)), raising=False)
        answers = {name: self.answer(name) for name in m.HOST_PROTOTYPES["kernel32"]}
        self.api, _ = layer(m.Host, answers, error=5)
        self.api.token = lambda process: self.token
        self.api.sid = self.sid
        self.api.known_folder = lambda name: Path("/local")

    @contextlib.contextmanager
    def sid(self, text):
        self.log.append(("sid", text))
        yield 4096
        self.log.append(("free", text))

    def answer(self, name):
        def call(*arguments):
            self.log.append(name)
            if self.fail == name:
                return 0xFFFFFFFF if name == "ResumeThread" else 0
            if name == "InitializeProcThreadAttributeList" and arguments[0] is None:
                arguments[3]._obj.value = 64
            if name == "UpdateProcThreadAttribute":
                self.log.append((name, arguments[2], arguments[4]))
            if name == "SetInformationJobObject":
                self.limits = arguments[2]._obj.BasicLimitInformation.LimitFlags
            if name == "CreateProcessW":
                self.created = arguments
                info = arguments[9]._obj
                info.hProcess, info.hThread, info.dwProcessId = 71, 72, 73
            if name == "CreateJobObjectW":
                return 70
            if name == "CloseHandle":
                self.log.append(("closed", arguments[0]))
            return 1
        return call

    def start(self, capabilities=()):
        return self.api.start([r"C:\Studio\python.exe", "-IB", "a b.py"], {"b": "2", "A": "1"}, r"C:\Studio", BOX,
                              list(capabilities), 0, 1, 1)


def test_a_program_starts_only_inside(monkeypatch):
    kernel = Kernel(monkeypatch)
    child = kernel.start()
    assert (child.process, child.pid, child.job) == (71, 73, 70)
    order = [name for name in kernel.log if isinstance(name, str)]
    wanted = ["CreateJobObjectW", "SetInformationJobObject", "CreateProcessW", "AssignProcessToJobObject", "ResumeThread"]
    assert [name for name in order if name in wanted] == wanted
    assert "TerminateProcess" not in order and ("closed", 72) in kernel.log and ("closed", 70) not in kernel.log
    assert kernel.limits == 0x2000
    created = kernel.created
    assert created[0] == r"C:\Studio\python.exe" and created[1].value == r'C:\Studio\python.exe -IB "a b.py"'
    assert created[5] == 0x4 | 0x80000 | 0x400 | 0x08000000
    # Windows needs three folders of the person to start anything in a container, and `nul` can only be opened outside
    block = dict(line.split("=", 1) for line in created[6][:].rstrip("\0").split("\0"))
    nothing = int(block.pop("STUDIO_NOTHING"))
    local = str(Path("/local"))
    assert block == {"A": "1", "b": "2", "LOCALAPPDATA": local, "TEMP": str(Path("/local/Temp")), "TMP": str(Path("/local/Temp"))}
    assert nothing not in (1000, 1001) and ("inherit", nothing, True) in kernel.log
    # Three handles for three streams and `nul`: Windows refuses a list with the same one twice
    assert {n for n in kernel.log if isinstance(n, tuple) and n[0] == "UpdateProcThreadAttribute"} == {
        ("UpdateProcThreadAttribute", 0x20009, 24), ("UpdateProcThreadAttribute", 0x20002, 24)}
    assert [n for n in kernel.log if n[0] == "inherit" and not n[2]]  # nobody else inherits them later


@pytest.mark.parametrize("step", ["CreateJobObjectW", "SetInformationJobObject", "UpdateProcThreadAttribute", "CreateProcessW",
                                  "AssignProcessToJobObject", "ResumeThread"])
def test_a_failed_step_leaves_no_program(monkeypatch, step):
    kernel = Kernel(monkeypatch)
    kernel.fail = step
    with pytest.raises(OSError):
        kernel.start()
    started = step in ("AssignProcessToJobObject", "ResumeThread")
    assert ("TerminateProcess" in kernel.log) == started
    assert step == "ResumeThread" or "ResumeThread" not in kernel.log
    assert step == "CreateJobObjectW" or ("closed", 70) in kernel.log


@pytest.mark.parametrize("token", [guard.Token(False, None, []), guard.Token(True, BOX + "1", []), guard.Token(True, BOX, ["S-1-15-3-1"])])
def test_a_program_outside_its_container_never_runs(monkeypatch, token):
    kernel = Kernel(monkeypatch, token)
    with pytest.raises(PermissionError):
        kernel.start()
    assert "ResumeThread" not in kernel.log and "TerminateProcess" in kernel.log


def test_capabilities_are_passed_and_checked(monkeypatch):
    kernel = Kernel(monkeypatch, guard.Token(True, BOX, [m.INTERNET_CLIENT]))
    kernel.start([m.INTERNET_CLIENT])
    assert ("sid", m.INTERNET_CLIENT) in kernel.log


def test_environment_block():
    assert m.environment_block({"b": "2", "A": "1"}) == "A=1\0b=2\0\0"
    for bad in ({"a": "x\0y"}, {"a=b": "1"}, {"": "1"}):
        with pytest.raises(ValueError):
            m.environment_block(bad)


# ---- who may change what ---------------------------------------------------------------------------
@pytest.fixture
def policy(windows):
    file = m.policy_path()
    file.parent.mkdir()
    file.write_text("{}")
    windows.lists[file.parent] = m.Security(m.ADMINS, [m.Ace(0, 3, FULL, m.ADMINS), m.Ace(0, 3, 0x1200A9, USERS), m.Ace(0, 2, 0x116, USERS)])
    windows.lists[file] = m.Security(m.ADMINS, [m.Ace(0, 16, FULL, m.ADMINS), m.Ace(0, 16, 0x1200A9, USERS)])
    return file


def test_a_policy_of_the_administrators_is_trusted(windows, policy):
    assert m.trusted(policy) is True
    assert m.trusted(policy.with_name("other.json")) is False


@pytest.mark.parametrize("where,owner,aces", [
    ("file", USER, [m.Ace(0, 0, FULL, m.ADMINS)]),
    ("file", m.ADMINS, None),
    ("file", m.ADMINS, [m.Ace(0, 0, 0x2, USERS)]),            # write
    ("file", m.ADMINS, [m.Ace(0, 0, 0x100, USERS)]),          # attributes
    ("file", m.ADMINS, [m.Ace(0, 0, 0x40000, USER)]),         # WRITE_DAC
    ("file", m.ADMINS, [m.Ace(0, 0, 0x10000000, "S-1-1-0")]),  # everybody everything
    ("file", m.ADMINS, [m.Ace(5, 0, 0x1, None)]),             # an entry nobody can read
    ("folder", USER, [m.Ace(0, 0, FULL, m.ADMINS)]),
    ("folder", m.ADMINS, [m.Ace(0, 0, 0x40, USERS)]),         # delete what is in it
    ("folder", m.ADMINS, [m.Ace(0, 0, 0x10000, USERS)]),      # rename the folder
])
def test_a_policy_others_can_change_is_refused(windows, policy, where, owner, aces):
    item = policy if where == "file" else policy.parent
    windows.lists[item] = m.Security(owner, aces)
    with pytest.raises(PermissionError):
        m.trusted(policy)


def test_a_link_is_never_trusted(windows, policy, tmp_path):
    real = policy.parent.rename(tmp_path / "elsewhere")
    policy.parent.symlink_to(real)
    with pytest.raises(PermissionError):
        m.trusted(policy)


def test_deny_and_inherit_only_entries_give_nothing(windows, policy):
    windows.lists[policy] = m.Security(m.ADMINS, [m.Ace(1, 0, FULL, USERS), m.Ace(0, 8, FULL, CREATOR)])
    assert m.trusted(policy)


def test_own_folder(windows):
    m.secure_folder(m.root())
    assert names(windows, "folder")[0][2].startswith("D:P(") and USER in names(windows, "folder")[0][2]
    m.secure_folder(m.root())
    windows.lists[m.root()] = m.Security(USER, [m.Ace(0, 3, 0x1, OTHER)])
    with pytest.raises(PermissionError):
        m.secure_folder(m.root())


def test_places_come_from_windows_and_not_from_the_environment(windows, monkeypatch, tmp_path):
    monkeypatch.setenv("ProgramData", "/evil")
    monkeypatch.setenv("LOCALAPPDATA", "/evil")
    assert m.POLICY == tmp_path / "ProgramData/Cloudfree Studio/policy.json"
    assert m.VAULT == tmp_path / f"ProgramData/Cloudfree Studio/Enterprise/{USER}/Workspace.vhdx"
    assert m.ROOT == tmp_path / "Local/Cloudfree Studio Enterprise"


def test_only_one_supervisor(tmp_path, monkeypatch):
    held = set()

    def locking(fd, mode, count):
        if mode == 2 and "x" in held:
            raise OSError(13, "x")
        held.add("x") if mode == 2 else held.discard("x")

    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(locking=locking, LK_NBLCK=2, LK_UNLCK=0))
    with m.lock(tmp_path / ".lock"):
        with pytest.raises(BlockingIOError):
            m.lock(tmp_path / ".lock").__enter__()
    with m.lock(tmp_path / ".lock"):
        pass


# ---- rights of the container ------------------------------------------------------------------------
def test_grants_stay_inside_the_folder(windows, tmp_path):
    folder = tmp_path / "data"
    (folder / "own").mkdir(parents=True)
    (folder / "plain").mkdir()
    windows.lists[folder / "own"] = m.Security(USER, [m.Ace(0, 3, FULL, USER)])  # as Python makes it with mode 0o700
    m.allow(folder, BOX, m.MODIFY)
    assert names(windows, "grant") == [("grant", folder, BOX, m.MODIFY), ("grant", folder / "own", BOX, m.MODIFY)]
    assert not {c[2] for c in names(windows, "grant")} & {m.ALL_APP_PACKAGES}


def test_programs_are_granted_once(windows, tmp_path):
    m.allow(tmp_path / "Studio", BOX, m.READ)
    m.allow(tmp_path / "Studio", BOX, m.READ)
    assert len(names(windows, "grant")) == 1


def test_program_files_need_no_grant(windows, tmp_path):
    windows.lists[tmp_path / "Studio"] = m.Security(m.TRUSTED_INSTALLER, [
        m.Ace(0, 0, 0x1200A9, m.ALL_APP_PACKAGES), m.Ace(0, 11, 0xA0000000, m.ALL_APP_PACKAGES)])
    m.allow(tmp_path / "Studio", BOX, m.READ)
    assert not names(windows, "grant")


def test_no_grant_through_a_link_or_for_a_whole_profile(windows, tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / "out").symlink_to(tmp_path / "Studio")
    for bad in (folder, folder / "out", Path.home(), Path.home().parent, Path("/")):
        with pytest.raises(m.Problem, match="folder"):
            m.allow(bad, BOX, m.MODIFY)
    assert not names(windows, "grant")


def test_a_grant_that_does_not_stick_is_a_failure(windows, tmp_path, monkeypatch):
    monkeypatch.setattr(windows, "grant", lambda *_: None)
    with pytest.raises(m.Problem, match="appcontainer"):
        m.allow(tmp_path / "Studio", BOX, m.READ)


def test_folders_of_the_server_are_the_ones_it_uses(windows, tmp_path, monkeypatch):
    models = tmp_path / "big/models"
    models.mkdir(parents=True)
    monkeypatch.setenv("STUDIO_MODELS_DIR", str(models))
    for name in ("STUDIO_MODEL_DIR", "STUDIO_ENGINE_BIN", "STUDIO_ENGINE_MODELS"):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "data"
    home.mkdir()
    assert m.data_folders(home) == {home: m.MODIFY, models: m.MODIFY}


# ---- the volume ---------------------------------------------------------------------------------------
class Workspace:
    """What the tasks of SYSTEM do, on a drive that is a folder."""

    def __init__(self, host, method="XtsAes256"):
        self.host, self.seq, self.attached, self.method = host, 0, False, method
        self.image, self.mount = m.vault(), host.drive("W")
        self.stuck, self.ran, self.error, self.registered = False, [], "", True
        host.task = self.task
        host.dialog = self
        self.answer = True
        for name in ("bdeunlock.exe", r"WindowsPowerShell\v1.0\Modules\BitLocker\BitLocker.psd1"):
            file = Path(host.system(name))
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()

    def create(self):
        self.image.parent.mkdir(parents=True, exist_ok=True)
        self.image.write_bytes(b"vhdxfile")
        safe = m.Security(m.ADMINS, [m.Ace(0, 3, FULL, m.ADMINS), m.Ace(0, 3, 0x1200A9, USER)])
        self.host.lists[self.image.parent] = self.host.lists[self.image.parent.parent] = safe
        self.mount.mkdir(exist_ok=True)
        self.host.lists[self.mount] = m.Security(m.ADMINS, [m.Ace(0, 3, FULL, USER), m.Ace(0, 3, m.MODIFY, BOX)])
        self.registered = True
        return 0

    def poll(self):  # the dialog of Windows: the person has answered
        if self.answer:
            self.host.open.add(self.mount)
        return 0

    def task(self, name):
        if not self.registered:
            return SimpleNamespace(returncode=1, stderr=b"ERROR: not found", stdout=b"")
        self.ran.append(name)
        self.seq += 1
        ok = not self.error
        if name == "Attach" and ok:
            self.attached = True
            self.host.busy.add(self.image)
            self.host.volumes[self.mount] = "VOL"
        elif name != "Attach" and not (self.stuck and name == "Detach"):
            self.attached = False
            self.host.busy.discard(self.image)
            self.host.volumes.clear()
            self.host.open.clear()
        elif name != "Attach":
            ok = False
        unlocked = self.mount in self.host.open
        (self.image.parent / "state.json").write_text(json.dumps(dict(
            seq=self.seq, action=name, ok=ok, error=self.error, letter="W" if self.attached else "",
            volume="VOL" if self.attached else "", lock="Unlocked" if unlocked else "Locked",
            protection="On" if unlocked else "Unknown", method=self.method if unlocked else "None",
            status="FullyEncrypted" if unlocked else "Unknown")))
        return SimpleNamespace(returncode=0, stderr=b"", stdout=b"")


@pytest.fixture
def workspace(windows):
    return Workspace(windows)


def test_first_start_creates_the_workspace(windows, workspace):
    windows.elevated = [workspace.create]
    assert m.attach(m.vault()) == workspace.mount
    script = names(windows, "elevate")[0]
    assert "enterprise-setup.ps1" in script[2] and USER in script[2] and BOX in script[2] and "Create" in script[2]
    assert names(windows, "spawn") == [("spawn", "bdeunlock.exe", str(workspace.mount)[:2])]
    assert m.mounted(m.vault()) == ("VOL", workspace.mount)
    assert m.detach(m.vault()) and m.mounted(m.vault()) is None


def test_no_way_to_a_passphrase():
    source = (SCRIPTS / "modes_windows.py").read_text()
    assert "getpass" not in source and "password.encode" not in source
    assert m.own_password is True and m.wrong_passphrase(None) is False


def test_a_backup_of_another_account_says_so(windows, workspace, monkeypatch):
    workspace.create()
    workspace.answer = False  # Windows shows no file system to this account, although the volume is unlocked
    real = workspace.task

    def task(name):
        done = real(name)
        file = m.vault().parent / "state.json"
        if workspace.ran.count("Attach") > 1 and name == "Attach":
            file.write_text(json.dumps(json.loads(file.read_text()) | {"lock": "Unlocked"}))
        return done

    windows.task = task
    monkeypatch.setattr(m.ask_to_unlock, "__defaults__", (0, 0))
    with pytest.raises(m.Problem, match="account"):
        m.attach(m.vault())
    assert not workspace.attached


@pytest.mark.parametrize("answer", [None, 2, 0xC000013A])
def test_a_refused_prompt_is_a_cancel(windows, workspace, answer):
    windows.elevated = [answer]
    assert m.attach(m.vault()) is None
    assert not workspace.ran


@pytest.mark.parametrize("answer,key", [(1, "create"), (4, "bitlocker"), (win_error(5), "setup")])
def test_a_failed_setup_says_why(windows, workspace, answer, key):
    windows.elevated = [answer]
    with pytest.raises(m.Problem) as caught:
        m.attach(m.vault())
    assert caught.value.key == key


def test_a_script_the_person_could_change_is_never_started_as_administrator(windows, workspace, monkeypatch, tmp_path):
    script = tmp_path / m.SETUP
    monkeypatch.setattr(m, "BASE", tmp_path)
    with pytest.raises(m.Problem, match="program"):  # not there
        m.setup("Create")
    script.touch()
    windows.lists[script] = m.Security(m.ADMINS, [m.Ace(0, 3, FULL, USER)])
    with pytest.raises(m.Problem, match="program"):
        m.setup("Create")
    assert not names(windows, "elevate")
    windows.lists[script] = windows.lists[tmp_path] = m.Security(m.ADMINS, [m.Ace(0, 3, 0x1200A9, USERS)])
    windows.elevated = [0]
    assert m.setup("Create") is True


def test_windows_home_is_refused_before_anything_else(windows, workspace):
    windows.named_edition = "CoreSingleLanguage"
    with pytest.raises(m.Problem, match="bitlocker"):
        m.attach(m.vault())
    with pytest.raises(m.Problem, match="bitlocker"):
        m.prepare("enterprise")
    m.prepare("offline")
    assert not windows.calls


def test_missing_bitlocker_tools(windows):
    with pytest.raises(m.Problem, match="bitlocker"):
        m.require_bitlocker()


def test_cancelled_dialog_detaches_again(windows, workspace, monkeypatch):
    workspace.create()
    workspace.answer = False
    monkeypatch.setattr(m, "ask_to_unlock", lambda mount: False)
    assert m.attach(m.vault()) is None
    assert not workspace.attached


def test_the_dialog_ends_without_an_answer(windows, workspace):
    workspace.create()
    workspace.answer = False
    assert m.ask_to_unlock(workspace.mount, 0.01, 0.05) is False


def test_missing_tasks_are_registered_again(windows, workspace):
    workspace.create()
    workspace.registered = False
    windows.elevated = [workspace.create]
    assert m.attach(m.vault()) == workspace.mount


@pytest.mark.parametrize("break_it", ["method", "protection", "volume", "access", "error"])
def test_a_volume_that_is_not_as_it_should_be_is_closed(windows, workspace, monkeypatch, break_it):
    workspace.create()
    if break_it == "method":
        workspace.method = "XtsAes128"
    if break_it == "error":
        workspace.error = "The workspace is not encrypted"
    if break_it == "access":
        windows.lists[workspace.mount] = m.Security(m.ADMINS, [m.Ace(0, 3, 0x1200A9, USERS)])
    if break_it == "volume":
        monkeypatch.setattr(windows, "volume", lambda mount: "ANOTHER")
    if break_it == "protection":
        real = m.read_state
        monkeypatch.setattr(m, "read_state", lambda folder: (s := real(folder)) and {**s, "protection": "Off"})
    with pytest.raises((subprocess.CalledProcessError, PermissionError)) as caught:
        m.attach(m.vault())
    if break_it == "error":
        assert b"not encrypted" in caught.value.stderr
    assert not workspace.attached and workspace.ran[-1] == "Eject"


def test_a_state_others_could_write_is_not_believed(windows, workspace):
    workspace.create()
    windows.lists[m.vault().parent / "state.json"] = m.Security(USER, [m.Ace(0, 0, FULL, USER)])
    with pytest.raises(m.Problem, match="folder"):
        m.attach(m.vault())


def test_open_files_stop_a_detach_until_it_is_forced(windows, workspace):
    workspace.create()
    m.attach(m.vault())
    workspace.stuck = True
    assert m.detach(m.vault()) is False and m.mounted(m.vault())
    assert m.detach(m.vault(), force=True) is True


def test_a_detach_that_cannot_run_never_looks_like_success(windows, workspace):
    workspace.create()
    m.attach(m.vault())
    workspace.registered = False
    with pytest.raises(m.Problem, match="volume"):
        m.detach(m.vault(), force=True)


def test_an_attached_file_without_a_report_counts_as_open(windows, workspace):
    workspace.create()
    windows.busy.add(m.vault())
    assert m.mounted(m.vault()) == (str(m.vault()), None)
    windows.busy.clear()
    assert m.mounted(m.vault()) is None


def test_a_task_that_never_answers(windows, workspace):
    workspace.create()
    windows.task = lambda name: SimpleNamespace(returncode=0)
    with pytest.raises(m.Problem, match="volume"):
        m.task(m.vault(), "Attach", seconds=0.3)


def vhdx(parent=False, tables=2, logs=(b"", b""), damaged=()):
    """The parts of a VHDX that `valid` reads. The second header is the newer one."""
    data = bytearray(0x210000)
    data[:8] = b"vhdxfile"
    for number, (place, log) in enumerate(zip(m.HEADERS, logs)):
        struct.pack_into("<4sIQ32x16s", data, place, b"head", 0, 7 + number, log)
        struct.pack_into("<I", data, place + 4, m.crc32c(data[place:place + 4096]) ^ (number in damaged))
    for table in m.REGION_TABLES[:tables]:
        struct.pack_into("<4sIII", data, table, b"regi", 0, 1, 0)
        struct.pack_into("<16sQII", data, table + 16, m.METADATA_REGION, 0x200000, 0x10000, 1)
    struct.pack_into("<8sHH", data, 0x200000, b"metadata", 0, 1)
    struct.pack_into("<16sIIII", data, 0x200020, m.FILE_PARAMETERS, 0x1000, 8, 4, 0)
    struct.pack_into("<II", data, 0x201000, 1 << 25, 2 if parent else 0)
    return bytes(data)


def test_valid_backup(tmp_path):
    file = tmp_path / "a.vhdx"
    for content, good in ((vhdx(), True), (vhdx(tables=1), True), (vhdx(parent=True), False), (vhdx(tables=0), False),
                          (b"vhdxfile", False), (b"other", False),
                          # Windows writes a waiting log into the file first: it could add the name of a parent
                          (vhdx(logs=(b"", b"x" * 16)), False), (vhdx(logs=(b"x" * 16, b"")), True),
                          (vhdx(logs=(b"x" * 16, b""), damaged=[1]), False), (vhdx(logs=(b"", b"x" * 16), damaged=[1]), True),
                          (vhdx(damaged=[0, 1]), False)):
        file.write_bytes(content)
        assert m.valid(file) is good
    file.write_bytes(vhdx())
    (tmp_path / "link.vhdx").symlink_to(file)
    assert not m.valid(tmp_path / "link.vhdx") and not m.valid(tmp_path / "none") and not m.valid(tmp_path)


def test_checksum_of_a_disk_header():
    assert m.crc32c(b"123456789") == 0xE3069283  # the check value of CRC-32C


def test_copy_keeps_the_content_and_the_first_day(windows, tmp_path):
    source, target = tmp_path / "a.vhdx", tmp_path / "b.vhdx"
    source.write_bytes(vhdx())
    if not hasattr(source.stat(), "st_birthtime"):
        pytest.skip("this file system has no creation time")
    m.copy(source, target)
    assert m.fingerprint(source) == m.fingerprint(target)
    assert names(windows, "created") == [("created", target, m.created(source))]


def test_restore_asks_an_administrator(windows, workspace, tmp_path):
    workspace.create()
    kept = m.vault().with_name("Replaced-2026-12-22-100000.vhdx")
    windows.elevated = [lambda: kept.touch() or 0]
    assert m.restore(m.vault(), tmp_path / "Save it.vhdx") == kept
    assert "Restore" in names(windows, "elevate")[0][2] and '"' + str(tmp_path / "Save it.vhdx") + '"' in names(windows, "elevate")[0][2]
    windows.elevated = [None]
    with pytest.raises(m.Problem, match="setup"):
        m.restore(m.vault(), tmp_path / "x.vhdx")


def test_the_trash_on_another_drive(windows, workspace, monkeypatch):
    workspace.create()
    m.root().mkdir()

    def rename(source, target):
        raise guard.failure("MoveFile", 17)

    monkeypatch.setattr(m.os, "rename", rename)
    monkeypatch.setattr(m, "created", lambda path: 1.0)  # Linux does not show the day a file was made
    good = m.fingerprint
    monkeypatch.setattr(m, "fingerprint", lambda path: str(path))  # the copy is not the same
    with pytest.raises(OSError):
        m.to_trash(m.vault())
    assert m.vault().exists() and not list((m.root() / ".trash").iterdir())
    monkeypatch.setattr(m, "fingerprint", good)
    m.to_trash(m.vault())
    kept, = (m.root() / ".trash").iterdir()
    assert not m.vault().exists() and kept.read_bytes() == b"vhdxfile"


def test_an_expired_workspace_goes_to_the_trash(windows, workspace):
    workspace.create()
    m.root().mkdir()
    m.to_trash(m.vault())
    assert not m.vault().exists() and len(list((m.root() / ".trash").glob("Workspace-*.vhdx"))) == 1


def test_places_do_not_come_from_the_environment(windows, monkeypatch):
    """Another value would show a second, empty state, and Studio would start in Standard unnoticed."""
    before = m.root(), m.vault(), m.policy_path()
    for name in ("LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "ProgramData", "USERPROFILE", "HOME"):
        monkeypatch.setenv(name, "/elsewhere")
    assert (m.root(), m.vault(), m.policy_path()) == before


# ---- the supervisor is killed ----
@pytest.fixture
def crashed(windows, workspace, monkeypatch, tmp_path):
    workspace.create()
    m.attach(m.vault())
    workspace.ran.clear()
    held = []

    @contextlib.contextmanager
    def lock(path):
        if held and held[0] == "somebody":
            raise BlockingIOError(path)
        held.append("me")
        yield
        held.clear()

    monkeypatch.setattr(m, "lock", lock)
    monkeypatch.setattr(m, "APP_ENDS", 0.3)
    monkeypatch.setattr(m.time, "sleep", lambda _: None)
    monkeypatch.setenv("CLOUDFREE_APP_BINARY", "/Studio/cloudfree.exe")
    return SimpleNamespace(workspace=workspace, held=held, windows=windows,
                           guard=lambda data=b"": m.guard_volume(m.vault(), tmp_path / ".lock", io_module.BytesIO(data)))


def test_guard_does_nothing_after_a_clean_end(crashed):
    assert crashed.guard(b"q") == 0 and not crashed.workspace.ran and crashed.workspace.attached


def test_guard_leaves_it_to_a_new_supervisor(crashed):
    crashed.held.append("somebody")
    assert crashed.guard() == 0 and not crashed.workspace.ran


def test_guard_closes_the_workspace(crashed):
    crashed.windows.found = [guard.Process(60, 1, "cloudfree.exe"), guard.Process(61, 1, "python.exe"), guard.Process(62, 1, "other.exe")]
    crashed.windows.images = {60: "/Studio/Cloudfree.exe", 62: "/other.exe"}
    crashed.windows.boxes = {61: BOX}
    assert crashed.guard() == 0
    assert crashed.workspace.ran == ["Detach"] and not crashed.workspace.attached
    assert crashed.windows.ended == [60, 61] and not crashed.held


def test_guard_goes_on_if_it_cannot_look(crashed, monkeypatch):
    look, first = m.mounted, [True]

    def mounted(image):
        if first:
            first.clear()
            raise win_error(5)
        return look(image)

    monkeypatch.setattr(m, "mounted", mounted)
    assert crashed.guard() == 0 and not crashed.workspace.attached


def test_guard_uses_force_and_says_when_even_that_fails(crashed, monkeypatch):
    crashed.workspace.stuck = True
    assert crashed.guard() == 0 and crashed.workspace.ran == ["Detach", "Eject"]
    m.attach(m.vault())
    texts = []
    crashed.windows.message = texts.append
    crashed.workspace.registered = False
    assert crashed.guard() == 1 and len(texts) == 1


def test_guardian_talks_to_its_process(monkeypatch, tmp_path):
    """The real pipe: a byte at a clean end, nothing if this process is gone."""
    real, seen = subprocess.Popen, []
    code = "import os, sys; os.write(1, b'r'); open(sys.argv[1], 'wb').write(sys.stdin.buffer.read(1) or b'gone')"

    def popen(command, creationflags, **options):
        seen.append((command, creationflags))
        if creationflags & m.CREATE_BREAKAWAY_FROM_JOB:
            raise PermissionError
        seen.append(real([sys.executable, "-c", code, str(tmp_path / "said")], **options))
        return seen[-1]

    monkeypatch.setattr(m.subprocess, "Popen", popen)
    with m.guardian(tmp_path / "Workspace.vhdx", tmp_path / ".lock") as closed:
        assert seen[-1].poll() is None
        closed()
    assert (tmp_path / "said").read_bytes() == b"q"
    assert seen[0][0][-3:] == ["guard", str(tmp_path / "Workspace.vhdx"), str(tmp_path / ".lock")]
    with m.guardian(tmp_path / "Workspace.vhdx", tmp_path / ".lock"):
        pass  # nobody said that the workspace is closed
    seen[-1].wait(10)
    assert (tmp_path / "said").read_bytes() == b"gone"
    code = "raise SystemExit(1)"
    with pytest.raises(m.Problem, match="volume"):
        m.guardian(tmp_path / "Workspace.vhdx", tmp_path / ".lock").__enter__()

    def none(*_, **__):
        raise FileNotFoundError

    monkeypatch.setattr(m.subprocess, "Popen", none)
    with pytest.raises(m.Problem, match="volume"):
        m.guardian(tmp_path, tmp_path).__enter__()


# ---- session --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("now,answer", [((0, 1), False), ((0, 0), True), ((4, 1), True), ((0, -1), None), (win_error(5), None)])
def test_locked(windows, now, answer):
    windows.now = now
    assert m.locked() is answer


def test_idle_and_the_clock_that_starts_again():
    api, _ = layer(m.Host, {"GetTickCount": 500, "GetLastInputInfo": lambda info: setattr(info._obj, "dwTime", 0xFFFFFF00) or 1})
    assert api.idle_ticks() == 756


@pytest.mark.parametrize("answer,good", [(0, True), (1, False), (None, False), (win_error(5), False)])
def test_authorize(windows, answer, good):
    windows.elevated = [answer]
    assert m.authorize() is good


def test_leftovers(windows, tmp_path, monkeypatch):
    own, browser = str(tmp_path / "Studio/runtime/python.exe"), "/Browser/browser.exe"
    P = guard.Process
    windows.found = [P(50, 1, "app"), P(51, 50, "python.exe"), P(52, 50, "browser.exe"), P(53, 50, "old.exe"), P(54, 1, "in the box"),
                     P(55, 1, "on the volume"), P(56, 51, "llama"), P(57, 1, "somebody"), P(os.getpid(), 50, "me")]
    windows.times = {50: 100, 51: 101, 52: 102, 53: 5, 56: 103}
    windows.images = {51: own, 52: browser, 53: own, 55: r"w:\x.exe", 56: own}
    windows.boxes = {54: BOX}
    monkeypatch.setattr(m, "ours", lambda pid: windows.images.get(pid) == own)
    assert m.leftovers(50) == [51, 54, 56]
    assert m.leftovers(None, "W:\\") == [54, 55]
    ended = []
    m.kill(SimpleNamespace(pid=50, kill=lambda: ended.append(50)))
    assert ended == [50] and sorted(windows.ended) == [51, 56]  # not the browser, not somebody with an old number
    m.stop_leftovers(50)
    assert sorted(windows.ended) == [51, 54, 56]


def test_environment(windows, monkeypatch, tmp_path):
    for name, value in dict(LOCALAPPDATA="L", Path="C:\\evil", HTTPS_PROXY="p", CUDA_VISIBLE_DEVICES="1", PYTHONPATH="x").items():
        monkeypatch.setenv(name, value)
    env = m.environment("enterprise", tmp_path, tmp_path / "t")
    assert env["TEMP"] == env["TMP"] == env["TMPDIR"] == str(tmp_path / "t")
    assert env["LOCALAPPDATA"] == "L" and env["CUDA_VISIBLE_DEVICES"] == "1" and env["COMSPEC"].endswith("cmd.exe")
    assert "evil" not in env["PATH"] and all(str(tmp_path / "Windows") in part for part in env["PATH"].split(";"))
    assert "HTTPS_PROXY" not in env and "PYTHONPATH" not in env
    assert set(m.environment("standard", tmp_path, tmp_path)) == {"TEMP", "TMP", "TMPDIR"}
    assert all(name == name.upper() for name in env)


# ---- pipes -----------------------------------------------------------------------------------------------
def pipe_pair(host):
    listener = m.Listener(BOX)
    listener.settimeout(5)
    client = guard.connect_pipe(listener.address)
    return listener, listener.accept(), client


def test_pipe_speaks_both_ways_at_once(windows):
    listener, server, client = pipe_pair(windows)
    big = os.urandom(1_000_000)
    got = []
    reader = threading.Thread(target=lambda: got.append(m.exactly(server, len(big))))
    reader.start()  # waits in a read while the same end writes
    server.sendall(b"hello")
    assert client.recv(100) == b"hello"
    client.sendall(big)
    reader.join(20)
    assert got == [big]
    client.close()
    assert server.recv(10) == b""
    with pytest.raises(OSError):
        server.sendall(b"x")
    server.close()
    listener.close()


def test_pipe_timeout_and_abort(windows):
    listener, server, client = pipe_pair(windows)
    server.settimeout(0.05)
    with pytest.raises(TimeoutError):
        server.recv(1)
    with pytest.raises(TimeoutError):
        server.sendall(bytes(300_000))  # nobody reads
    server.settimeout(None)
    ended = []

    def wait():
        try:
            client.recv(1_000_000), client.recv(1)
        except OSError:
            ended.append(True)

    thread = threading.Thread(target=wait)
    thread.start()
    time.sleep(0.05)
    client.close()  # returns only after the read has left
    thread.join(5)
    assert ended == [True]
    with pytest.raises(OSError):
        client.recv(1)
    listener.close()


def test_the_pipe_admits_only_this_user_and_the_container(windows):
    listener = m.Listener(BOX)
    _, name, sddl, first = names(windows, "pipe")[0]
    assert re.fullmatch(r"\\\\\.\\pipe\\cloudfree-studio-[0-9a-f]{32}", name) and first
    assert sddl == f"D:P(A;;FA;;;{USER})(A;;0x12018b;;;{BOX})S:(ML;;NW;;;LW)"
    listener.settimeout(0.05)
    with pytest.raises(TimeoutError):
        listener.accept()
    windows.client = "S-1-15-2-9"  # another container
    guard.connect_pipe(listener.address)
    listener.settimeout(0.2)
    with pytest.raises(TimeoutError):
        listener.accept()
    windows.client = BOX
    guard.connect_pipe(listener.address)
    assert isinstance(listener.accept(), guard.Pipe)
    assert not any(call[3] for call in names(windows, "pipe")[1:])
    listener.close()


def test_the_client_does_not_lend_its_identity(windows, io):
    listener = m.Listener(BOX)
    guard.broker_connect(listener.address)
    _, access, flags = io.opened[-1]
    assert access == 0x12018B and not access & 0x4 and flags & 0x110000 == 0x110000
    with pytest.raises(OSError):
        guard.connect_pipe(r"\\.\pipe\none", timeout=0.05)


def test_the_supervisors_service_works_over_the_pipe(windows, monkeypatch, tmp_path):
    """`serve` in studio_modes.py and `_broker` in platform_support.py, as they are."""
    source = (SCRIPTS / "studio_modes.py").read_text()
    assert "conn = conn if PC else conn[0]" in source  # `accept` returns only the connection here
    address, listener = m.listen(tmp_path)
    listener.settimeout(5)
    got = []

    def serve():
        with listener.accept() as conn:
            conn.settimeout(3)
            got.append(conn.recv(100))
            conn.sendall(b"file")

    thread = threading.Thread(target=serve)
    thread.start()
    with guard.broker_connect(address) as channel:
        channel.sendall(b"request")
        assert m.exactly(channel, 4) == b"file" and channel.recv(1) == b""
    thread.join(5)
    assert got == [b"request"]
    listener.close()


# ---- the relay --------------------------------------------------------------------------------------------
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        Handler.host = self.headers["Host"]
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send_response(200)
        self.send_header("Connection", "close")
        self.end_headers()
        for number in range(5):
            self.wfile.write(b"data: %d\n\n" % number)
            time.sleep(0.05)
        self.close_connection = True

    def log_message(self, *_):
        pass


@pytest.fixture
def relay(windows):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    window, listener = m.loopback_listener(0), m.Listener(BOX)
    outside = m.Outside(window, listener)
    target = [server.server_address[1]]
    m.Inside(listener.address, lambda: target[0])
    yield SimpleNamespace(port=window.getsockname()[1], target=target, outside=outside)
    server.shutdown()
    window.close()


def post(port, body):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    connection.request("POST", "/", body)
    answer = connection.getresponse()
    data = answer.read()
    connection.close()
    return data, Handler.host


def test_relay_carries_a_large_body_and_the_address_of_the_window(relay):
    body = os.urandom(20_000_000)
    data, host = post(relay.port, body)
    assert data == body and host == f"127.0.0.1:{relay.port}"


def test_relay_streams(relay):
    connection = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=20)
    connection.request("GET", "/")
    answer = connection.getresponse()
    start, times = time.monotonic(), []
    while line := answer.readline():
        times.append((line, time.monotonic() - start))
    events = [t for line, t in times if line.startswith(b"data")]
    assert len(events) == 5 and events[-1] - events[0] > 0.1  # one after the other, not all at the end


def test_relay_many_at_once(relay):
    bodies, results = [os.urandom(200_000 + n) for n in range(20)], {}
    threads = [threading.Thread(target=lambda n=n: results.update({n: post(relay.port, bodies[n])[0]})) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert results == dict(enumerate(bodies))


def test_relay_half_closed(relay):
    """The client says that it is done and still gets the whole answer."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        relay.target[0] = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", relay.port), timeout=10) as client:
            client.sendall(b"question")
            client.shutdown(socket.SHUT_WR)
            peer = server.accept()[0]
            peer.settimeout(10)
            assert peer.recv(100) == b"question" and peer.recv(100) == b""
            peer.sendall(b"answer" * 1000)
            peer.close()
            got = b""
            while data := client.recv(65536):
                got += data
            assert got == b"answer" * 1000
    assert relay.outside.active.drain(5)


def test_relay_passes_on_a_broken_connection(relay):
    with socket.create_server(("127.0.0.1", 0)) as server:
        relay.target[0] = server.getsockname()[1]
        client = socket.create_connection(("127.0.0.1", relay.port), timeout=10)
        client.sendall(b"x")
        peer = server.accept()[0]
        peer.settimeout(10)
        peer.recv(1)
        m.reset(client)
        with pytest.raises(ConnectionResetError):
            peer.recv(1)  # not the ordinary end
    assert relay.outside.active.drain(5)


@pytest.mark.parametrize("answer", [False, None])
def test_relay_turns_another_account_away(relay, windows, answer):
    """The server in the container sees only this relay, so nobody else can notice it."""
    windows.own = answer
    with socket.create_server(("127.0.0.1", 0)) as server:
        relay.target[0] = server.getsockname()[1]
        with socket.socket() as client:
            client.settimeout(10)
            client.bind(("127.0.0.1", 0))  # known before: macOS can report the reset already while connecting
            mine = client.getsockname()
            with pytest.raises(OSError):
                client.connect(("127.0.0.1", relay.port))
                client.sendall(b"GET / HTTP/1.1\r\n\r\n")
                while client.recv(100):
                    pass
                raise OSError("closed")
        server.settimeout(0.3)
        with pytest.raises(TimeoutError):
            server.accept()
    assert windows.looked == [(guard.address(V4["loop"]), mine[1], relay.port)]
    windows.own = True
    assert relay.outside.active.drain(5) and not relay.outside.failed


def test_relay_without_the_list_lets_nobody_in(relay, monkeypatch):
    monkeypatch.setattr(guard, "own_client", lambda *_: (_ for _ in ()).throw(win_error(5)))
    with pytest.raises((OSError, http.client.HTTPException)):
        post(relay.port, b"x")
    assert relay.outside.active.drain(5) and not relay.outside.failed


def test_relay_before_the_server_listens(relay):
    relay.target[0] = 0
    with pytest.raises(OSError):
        post(relay.port, b"x")
    assert relay.outside.active.drain(5) and not relay.outside.failed


# ---- `serve` ------------------------------------------------------------------------------------------------
class Child:
    pid = 73

    def __init__(self, code=0, after=0.0, work=None):
        self.code, self.end, self.closed = code, time.monotonic() + after, False
        if work:
            threading.Thread(target=work, daemon=True).start()

    def wait(self, seconds=None):
        left = self.end - time.monotonic()
        if left > 0:
            time.sleep(min(left, seconds or left))
        return self.code if time.monotonic() >= self.end else None

    def close(self):
        self.closed = True


@pytest.fixture
def ready(windows, monkeypatch, tmp_path):
    home = tmp_path / "data"
    home.mkdir()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    for name in [n for n in os.environ if n.startswith("STUDIO_")]:
        monkeypatch.delenv(name)
    for name, value in dict(STUDIO_MODE="offline", STUDIO_PORT=str(port), STUDIO_HOME=str(home), TEMP=str(home / "none")).items():
        monkeypatch.setenv(name, value)
    checked, seen = [], []
    monkeypatch.setitem(sys.modules, "studio_modes", SimpleNamespace(verify_policy=lambda *a: checked.append(a)))

    def start(command, env, stdin, stdout):
        seen.append(SimpleNamespace(command=command, env=env, child=Child()))
        return seen[-1].child

    windows.start_child = start
    return SimpleNamespace(home=home, port=port, checked=checked, seen=seen, windows=windows)


def test_serve_checks_and_starts(ready, monkeypatch):
    monkeypatch.setenv("STUDIO_POLICY", '{"idle_minutes": 3}')
    monkeypatch.setenv("STUDIO_POLICY_CHECKED", "forged")
    monkeypatch.setenv("STUDIO_VAULT_CHECKED", "forged")
    assert m.serve() == 0
    assert ready.checked == [("offline", {"idle_minutes": 3})]
    env = ready.seen[0].env
    assert env["STUDIO_POLICY_CHECKED"] == "1" and "STUDIO_VAULT_CHECKED" not in env
    assert env["STUDIO_PORT"] == str(ready.port) != env["STUDIO_OUTSIDE_PORT"]
    assert env["STUDIO_LOOK"].startswith("\\\\.\\pipe\\cloudfree-studio-") and env["STUDIO_LOOK"] not in env["STUDIO_INSIDE"]
    inside = json.loads(env["STUDIO_INSIDE"])
    assert inside["temp"] == str(ready.home / "tmp") and inside["pipe"].startswith("\\\\.\\pipe\\cloudfree-studio-")
    assert ready.seen[0].command == [sys.executable, "-IB", str(SCRIPTS / "modes_windows.py"), "inside"]
    assert names(ready.windows, "start")[0][2] == ()  # no capability
    assert ready.seen[0].child.closed


@pytest.mark.parametrize("code,passed", [(0, 0), (75, 75), (76, 76), (77, 77), (78, 78), (0xC0000005, -1073741819)])
def test_exit_codes_come_through(ready, code, passed):
    ready.windows.start_child = lambda *_: Child(code)
    assert m.serve() == passed


def refuse_policy(ready, monkeypatch):
    def verify(*_):
        raise PermissionError("Security policy changed")
    monkeypatch.setitem(sys.modules, "studio_modes", SimpleNamespace(verify_policy=verify))


def forged_mark(ready, monkeypatch):
    monkeypatch.setenv("STUDIO_POLICY_CHECKED", "1")
    refuse_policy(ready, monkeypatch)


BREAK = {
    "policy": refuse_policy,
    "policy with a forged mark": forged_mark,
    "policy that is no JSON": lambda r, p: p.setenv("STUDIO_POLICY", "{"),
    "mode": lambda r, p: p.setenv("STUDIO_MODE", "standard"),
    "no mode": lambda r, p: p.delenv("STUDIO_MODE"),
    "port": lambda r, p: p.setenv("STUDIO_PORT", "0"),
    "relative home": lambda r, p: p.setenv("STUDIO_HOME", "data"),
    "not the encrypted volume": lambda r, p: p.setenv("STUDIO_MODE", "enterprise"),
    "container": lambda r, p: p.setattr(r.windows, "container_sid", lambda name: (_ for _ in ()).throw(win_error(5))),
    "rights": lambda r, p: p.setattr(r.windows, "grant", lambda *_: (_ for _ in ()).throw(win_error(5))),
    "a link in the data": lambda r, p: (r.home / "x").symlink_to("/"),
    "pipe": lambda r, p: p.setattr(r.windows, "create_pipe", lambda *_, **__: (_ for _ in ()).throw(win_error(5))),
}


@pytest.mark.parametrize("name", BREAK)
def test_every_failure_ends_without_a_server(ready, monkeypatch, capfd, name):
    BREAK[name](ready, monkeypatch)
    assert m.serve() == 78
    assert not ready.seen and not names(ready.windows, "start")
    assert "did not start in its locked mode" in capfd.readouterr().err


def test_a_taken_port_ends_without_a_server(ready):
    with socket.socket() as other:
        other.bind(("127.0.0.1", ready.port))
        other.listen()
        assert m.serve() == 78
    assert not ready.seen


def test_a_start_that_windows_refuses(ready):
    def start(*_):
        raise PermissionError("The program did not start in its container")
    ready.windows.start_child = start
    assert m.serve() == 78


def test_a_broken_relay_ends_the_server(ready, monkeypatch, capfd):
    children = []
    ready.windows.start_child = lambda *_: children.append(Child(after=30)) or children[0]
    monkeypatch.setattr(m.Listener, "accept", lambda self: (_ for _ in ()).throw(win_error(5)))
    assert m.serve() == 1 and children[0].closed  # started, so not 78
    assert "broke" in capfd.readouterr().err


def test_enterprise_serves_only_the_unlocked_workspace(ready, monkeypatch):
    workspace = Workspace(ready.windows)
    workspace.create()
    mount = m.attach(m.vault())
    monkeypatch.setenv("STUDIO_MODE", "enterprise")
    monkeypatch.setenv("STUDIO_HOME", str(mount))
    # A folder instead of a drive on this Mac
    monkeypatch.setattr(guard, "is_drive", lambda path: Path(path) in (mount, Path("/")))
    assert m.serve() == 0
    env = ready.seen[0].env
    assert env["STUDIO_VAULT_CHECKED"] == str(mount)
    assert {c[1] for c in names(ready.windows, "grant")} <= {m.programs()[0], mount / "tmp"}
    ready.windows.open.clear()  # locked again
    assert m.serve() == 78 and len(ready.seen) == 1


def test_a_request_goes_all_the_way(ready):
    """Window -> `serve` -> pipe -> the thread inside -> server."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def start(command, env, stdin, stdout):
        name = json.loads(env["STUDIO_INSIDE"])["pipe"]
        return Child(75, 1.5, lambda: m.Inside(name, lambda: server.server_address[1]))

    ready.windows.start_child, codes = start, []
    ready.windows.client = m.container("offline")
    thread = threading.Thread(target=lambda: codes.append(m.serve()))
    thread.start()
    time.sleep(0.3)
    assert post(ready.port, b"hello") == (b"hello", f"127.0.0.1:{ready.port}")
    thread.join(20)
    server.shutdown()
    assert codes == [75]


# ---- `inside` -------------------------------------------------------------------------------------------------
@pytest.fixture
def box(windows, monkeypatch, tmp_path):
    import studio_server
    import tempfile

    temp = tmp_path / "temp"
    temp.mkdir()
    pipes = ModuleType("asyncio.windows_utils")
    pipes._winapi = SimpleNamespace(CreateNamedPipe=lambda name, *_: name, CreateFile=lambda name, *_: name, X=7)
    monkeypatch.setitem(sys.modules, "asyncio.windows_utils", pipes)
    monkeypatch.setattr(sys.modules["asyncio"], "windows_utils", pipes, raising=False)
    for name in ("TEMP", "TMP", "TMPDIR", "LOCALAPPDATA", "APPDATA"):
        monkeypatch.setenv(name, "/somewhere")
    monkeypatch.setenv("STUDIO_INSIDE", json.dumps({"pipe": r"\\.\pipe\x", "temp": str(temp)}))
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.setattr(os, "mkdir", os.mkdir)
    for name in ("loopback_sockets", "port_answers"):
        monkeypatch.setattr(studio_server, name, getattr(studio_server, name))
    monkeypatch.setattr(guard, "check_sandbox", lambda: None)
    monkeypatch.setattr(guard, "null_device", lambda: None)
    monkeypatch.setattr(peer, "checked_outside", False)
    modes = []
    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(
        SEM_FAILCRITICALERRORS=1, SEM_NOGPFAULTERRORBOX=2, SetErrorMode=modes.append))
    started = []
    monkeypatch.setattr(m, "Inside", lambda name, port: started.append((name, port)) or SimpleNamespace(active=m.Counter()))
    return SimpleNamespace(temp=temp, pipes=pipes, server=studio_server, started=started, error_modes=modes,
                           monkeypatch=monkeypatch)


def test_inside_becomes_the_server(box):
    def main():
        assert os.environ["TEMP"] == os.environ["LOCALAPPDATA"] == str(box.temp) and "STUDIO_INSIDE" not in os.environ
        assert box.server.port_answers(8820) is False
        assert box.error_modes == [3]  # before the server starts an engine
        with box.server.loopback_sockets("127.0.0.1", 8820)[0] as sock:
            port = sock.getsockname()[1]
            assert port != 8820 and box.started[0][1]() == port
        fixed = box.pipes._winapi
        assert fixed.CreateNamedPipe(r"\\.\pipe\python-pipe-1", 0) == r"\\.\pipe\LOCAL\python-pipe-1"
        # it can only see the relay, which has looked for it; nobody else gets a yes that way
        assert peer.account("127.0.0.1", 50000, 8820) == peer.OWN and peer.account("192.168.1.5", 50000, 8820) == peer.OTHER
        assert fixed.CreateFile(r"\\.\pipe\LOCAL\a") == r"\\.\pipe\LOCAL\a" and fixed.CreateFile("NUL") == "NUL" and fixed.X == 7
        raise SystemExit(76)

    box.monkeypatch.setattr(box.server, "main", main)
    with pytest.raises(SystemExit) as end:
        m.inside()
    assert end.value.code == 76


def test_inside_stops_without_the_lock(box, capfd):
    def check():
        raise RuntimeError("The network lock is missing")

    box.monkeypatch.setattr(guard, "check_sandbox", check)
    box.monkeypatch.setattr(box.server, "main", lambda: pytest.fail("the server started"))
    assert m.inside() == 78 and not box.started
    assert "network lock is missing" in capfd.readouterr().err


def test_new_folders_stay_open_to_the_container(monkeypatch):
    modes = []
    monkeypatch.setattr(os, "mkdir", lambda path, mode=0o777, *, dir_fd=None: modes.append(mode))
    guard.open_new_folders()
    os.mkdir("a", 0o700)
    os.mkdir("b")
    os.mkdir("c", mode=0o750)
    assert modes == [0o777, 0o777, 0o750]


@pytest.mark.parametrize("handed_in", [True, False])
def test_programs_get_the_null_device_from_outside(monkeypatch, tmp_path, handed_in):
    real, kept = os.open, os.open(os.devnull, os.O_RDWR)

    def refusing(path, flags, mode=0o777, *, dir_fd=None):
        if path == os.devnull:
            raise PermissionError(13, "Permission denied", path)
        return real(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", refusing)
    if handed_in:  # to the server itself
        monkeypatch.setenv("STUDIO_NOTHING", "1234")
        monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(open_osfhandle=lambda handle, flags: {1234: kept}[handle]))
        guard.null_device()
        assert "STUDIO_NOTHING" not in os.environ
    else:  # to a program of the server, as one of its streams
        guard.null_device(kept)
    for _ in range(2):  # each user closes its own copy
        assert subprocess.run([sys.executable, "-I", "-c", "import sys; print(1); sys.exit(len(sys.stdin.read()) + 7)"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL).returncode == 7
    os.close(os.open(tmp_path / "file", os.O_CREAT | os.O_WRONLY))
    assert (tmp_path / "file").exists()
    os.close(kept)


# ---- the checks of the server ----------------------------------------------------------------------------------
@pytest.fixture
def sandbox(monkeypatch):
    state = SimpleNamespace(token=guard.Token(True, BOX, []), refuse=lambda *_: win_error(10013), outside=TimeoutError("timed out"))
    monkeypatch.setattr(guard, "_proved", False)
    monkeypatch.setattr(guard, "win32", lambda: SimpleNamespace(token=lambda: state.token))
    monkeypatch.setattr(guard, "loopback_works", lambda: None)
    monkeypatch.setenv("STUDIO_OUTSIDE_PORT", "8821")

    class Probe:
        def __init__(self, family, kind):
            self.family, self.kind = family, kind

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def settimeout(self, _):
            pass

        def connect(self, target):
            state.tried = [*getattr(state, "tried", []), (self.family, self.kind)]
            error = state.refuse(self.family, self.kind)
            if error:
                raise error

    def connection(address, timeout):
        assert address == ("127.0.0.1", 8821)
        if state.outside:
            raise state.outside
        return contextlib.nullcontext()

    monkeypatch.setattr(guard.socket, "socket", Probe)
    monkeypatch.setattr(guard.socket, "create_connection", connection)
    return state


def test_the_lock_is_proven_for_both_families(sandbox):
    guard.check_sandbox()
    # Not UDP: Windows drops it without an error, so an answer would say nothing (`scripts/ci/modes_windows_check.py`)
    assert sandbox.tried == [(socket.AF_INET, socket.SOCK_STREAM), (socket.AF_INET6, socket.SOCK_STREAM)]
    guard.check_sandbox()  # a process keeps its token: asked only once
    assert len(sandbox.tried) == 2


def test_no_network_at_all_is_enough_if_the_computer_itself_is_closed(sandbox):
    sandbox.refuse = lambda *_: win_error(10051)
    guard.check_sandbox()
    sandbox.outside = win_error(10013)
    guard._proved = False
    guard.check_sandbox()


@pytest.mark.parametrize("change", [
    dict(token=guard.Token(False, None, [])),
    dict(token=guard.Token(True, BOX, [m.INTERNET_CLIENT])),
    dict(refuse=lambda *_: None),                                                   # reachable
    dict(refuse=lambda *_: TimeoutError("timed out")),                              # sent, but nobody answered
    dict(refuse=lambda f, k: None if f == socket.AF_INET6 else win_error(10013)),    # only IPv6 leaves
    dict(outside=None),                                                             # another program answers
    dict(outside=win_error(10061)),                                                 # refused by nobody listening: no proof
])
def test_a_gap_in_the_lock_is_found(sandbox, change):
    vars(sandbox).update(change)
    with pytest.raises(RuntimeError):
        guard.check_sandbox()


def test_the_launcher_is_needed(sandbox, monkeypatch):
    monkeypatch.delenv("STUDIO_OUTSIDE_PORT")
    with pytest.raises(RuntimeError, match="launcher"):
        guard.check_sandbox()


def test_own_programs_can_be_reached():
    guard.loopback_works()


def test_encrypted_image_believes_only_the_launcher(monkeypatch):
    token = guard.Token(True, BOX, [])
    monkeypatch.setattr(guard, "win32", lambda: SimpleNamespace(token=lambda: token))
    monkeypatch.delenv("STUDIO_VAULT_CHECKED", raising=False)
    assert guard.encrypted_image("/") is False
    monkeypatch.setenv("STUDIO_VAULT_CHECKED", "/")
    assert guard.encrypted_image("/") is True
    monkeypatch.setenv("STUDIO_VAULT_CHECKED", "/x")
    assert guard.encrypted_image("/x") is False  # not a drive
    token = guard.Token(False, None, [])
    monkeypatch.setenv("STUDIO_VAULT_CHECKED", "/")
    assert guard.encrypted_image("/") is False


def test_the_outside_answers_for_the_connections(windows, monkeypatch):
    address, me = guard.address, os.getpid()
    found = [guard.Socket("TCP", address(V4["lan"]), address(V4["out"]), 11), guard.Socket("UDP", address(V4["any"]), None, 12),
             guard.Socket("TCP", address(V4["out"]), address(V4["out"]), 99), guard.Socket("TCP", address(V4["loop"]), address(V4["loop"]), me),
             guard.Socket("TCP", address(V6["out"]), address(V6["out"]), 13)]
    jobs = []
    windows.job_processes = lambda job: jobs.append(job) or [me, 11, 12, 13]
    windows.connections = lambda: found
    windows.client = BOX
    listener = m.Listener(BOX)
    monkeypatch.setenv("STUDIO_LOOK", listener.address)
    m.answer(listener, SimpleNamespace(job=70))
    # 99 is not in the job: a connection of somebody else
    leaving = [{"pid": 11, "protocol": "TCP"}, {"pid": 12, "protocol": "UDP"}, {"pid": 13, "protocol": "TCP"}]
    assert guard.sockets(me) == (4, leaving) and guard.sockets() == (4, leaving) and set(jobs) == {70}
    found[:] = [guard.Socket("TCP", address(V4["lan"]), address(V4["out"]), 13)] * 5000
    assert len(guard.sockets()[1]) == 5000

    def broken(*_):
        raise win_error(5)

    # No list is never an empty list, and the next question gets an answer again
    windows.connections = broken
    with pytest.raises((RuntimeError, OSError)):
        guard.sockets()
    windows.connections, works = lambda: [], windows.job_processes
    windows.job_processes = broken
    with pytest.raises((RuntimeError, OSError)):
        guard.sockets()
    windows.job_processes = works
    assert guard.sockets() == (4, [])
    listener.close()
    monkeypatch.setattr(guard, "connect_pipe", lambda name, real=guard.connect_pipe: real(name, 0.1))
    with pytest.raises(OSError):
        guard.sockets()


# ---- approved downloads -------------------------------------------------------------------------------------------
class RealChild:
    """A real program instead of one in a container."""

    def __init__(self, command, stdin, stdout):
        self.process = subprocess.Popen(command, stdin=stdin, stdout=stdout, stderr=subprocess.DEVNULL)

    def wait(self, seconds=None):
        try:
            return self.process.wait(seconds)
        except subprocess.TimeoutExpired:
            return None

    def kill(self):
        self.process.kill()

    def close(self):
        self.kill()
        self.process.wait()


class Sink:
    def __init__(self, limit=None):
        self.data, self.limit = bytearray(), limit

    def settimeout(self, _):
        pass

    def sendall(self, data):
        self.data += data
        if self.limit and len(self.data) > self.limit:
            raise BrokenPipeError


def work(windows, code, sink=None, stop=None):
    windows.start_child = lambda command, env, stdin, stdout: RealChild(command, stdin, stdout)
    sink = sink or Sink()
    return m.run_worker([sys.executable, "-c", code], {"PATH": "."}, sink, b'{"job": 1}', stop or threading.Event()), sink


def test_worker_output_and_exit_code(windows):
    code, sink = work(windows, "import sys; d = sys.stdin.buffer.read(); sys.stdout.buffer.write(d * 30000); sys.exit(10)")
    assert code == 10 and sink.data == b'{"job": 1}' * 30000
    assert names(windows, "start")[0][2] == (m.INTERNET_CLIENT,)
    assert names(windows, "start")[0][1] != BOX and {c[3] for c in names(windows, "grant")} == {m.READ}


def test_worker_is_stopped(windows):
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    start = time.monotonic()
    code, _ = work(windows, "import time; time.sleep(60)", stop=stop)
    assert code == 1 and time.monotonic() - start < 20
    code, _ = work(windows, "import sys\nwhile True: sys.stdout.write('x' * 1000)", Sink(limit=5000))
    assert code == 1


def test_worker_must_be_in_its_container(monkeypatch):
    for token, good in ((guard.Token(True, BOX, [m.INTERNET_CLIENT]), True), (guard.Token(True, BOX, []), False),
                        (guard.Token(True, BOX, [m.INTERNET_CLIENT, "S-1-15-3-3"]), False), (guard.Token(False, None, []), False)):
        monkeypatch.setattr(guard, "win32", lambda token=token: SimpleNamespace(token=lambda: token))
        with contextlib.nullcontext() if good else pytest.raises(PermissionError):
            m.isolate_worker()


# ---- the setup script ------------------------------------------------------------------------------------------------
def test_setup_script_fits_powershell_5():
    assert not re.search(r"&&|\?\?|\|\||-Parallel\b|\?\.", SCRIPT)
    assert SCRIPT.isascii() and "ConvertTo-SecureString" not in SCRIPT and "AsPlainText" not in SCRIPT
    # In both languages, and every placeholder has a letter
    assert set(re.findall(r"\{(\w\w)\}", SCRIPT)) <= {"ae", "oe", "ue", "ss", "OE"}


def test_setup_script_and_backend_agree():
    task = SCRIPT.split("$TaskScript = @'\n")[1].split("\n'@")[0]
    for key in ("seq", "action", "ok", "error", "letter", "volume", "lock", "protection", "method", "status"):
        assert re.search(rf"\b{key} = ", task)
    assert "'Attach', 'Detach', 'Eject'" in task and r"$TaskPath = '\Cloudfree Studio" in SCRIPT
    assert "'Workspace.vhdx'" in task and "'state.json'" in task
    assert int(re.search(r"\$Replace = (\w+)", SCRIPT)[1], 16) == m.REPLACE
    assert int(re.search(r"\$Change = (\w+)", SCRIPT)[1], 16) == m.CHANGE
    assert int(re.search(r"\$Modify = '(\w+)'", SCRIPT)[1], 16) == m.MODIFY
    assert int(re.search(r"\$ReadOnly = '(\w+)'", SCRIPT)[1], 16) == m.READ
    assert m.TRUSTED_INSTALLER in SCRIPT and "-EncryptionMethod XtsAes256" in SCRIPT
    # SYSTEM never changes rights in the workspace: the person could put links there
    assert not re.search(r"icacls|SetAccessControl|setowner|Set-Acl", task)
    # Signing out ends all of Studio at once; the drive is ejected by the system
    assert "EventID=7002" in SCRIPT and "Trigger = $signOut" in SCRIPT and "'Eject') { $trigger" in SCRIPT
    # The tasks take nothing from the person who starts them
    assert "$(Arg" not in SCRIPT and task.count("param(") == 1


def test_setup_script_deletes_a_workspace_only_after_a_typed_word():
    remove = SCRIPT.split("function Remove-Setup")[1].split("# ---- main")[0]
    assert remove.index("$DeleteWorkspace") < remove.index("Read-Host") < remove.index("-ceq $word") < remove.index("$_.FullName -Force")
    assert "[switch]$DeleteWorkspace" in SCRIPT and "ForceDismount" not in remove


# ---- together with the supervisor -------------------------------------------------------------------------------------
@pytest.fixture
def supervisor(windows, monkeypatch):
    monkeypatch.setattr(m, "Problem", m.Problem)  # the supervisor puts its own class there
    return runpy.run_path(str(SCRIPTS / "studio_modes.py"), {"simulated_system": "win32"})


def test_everything_the_others_call_exists():
    for file, prefix in (("studio_modes.py", "PC"), ("model_worker.py", "backend")):
        used = set(re.findall(rf"\b{prefix}\.([A-Za-z_]+)", (SCRIPTS / file).read_text()))
        assert used and not {name for name in used if not hasattr(m, name)}


def test_supervisor_opens_and_closes_the_workspace(windows, workspace, supervisor):
    supervisor["own_folder"]()
    assert supervisor["ROOT"] == m.root() and supervisor["current_policy"]() == {}
    windows.elevated = [workspace.create]
    assert supervisor["unlock"](m.vault()) == workspace.mount
    workspace.stuck = True
    monkeypatched = supervisor["close_volume"].__globals__
    monkeypatched["ask"], monkeypatched["time"] = lambda *_, **__: "force", SimpleNamespace(sleep=lambda _: None)
    supervisor["close_volume"](m.vault())
    assert m.mounted(m.vault()) is None and workspace.ran[-1] == "Eject"


def test_supervisor_gets_the_reason(windows, workspace, supervisor):
    workspace.create()
    workspace.error = "The workspace is not encrypted"
    with pytest.raises(supervisor["Problem"]) as caught:
        supervisor["unlock"](m.vault())
    assert (caught.value.key, caught.value.detail) == ("damaged", "The workspace is not encrypted")


def test_real_policy_check_before_the_server(ready, supervisor, monkeypatch, policy):
    monkeypatch.setitem(sys.modules, "studio_modes", SimpleNamespace(verify_policy=supervisor["verify_policy"]))
    assert m.serve() == 0
    policy.write_text('{"force_enterprise": true}')
    assert m.serve() == 78 and len(ready.seen) == 1
