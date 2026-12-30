"""Windows: the locks of the Offline and Enterprise modes. Used by `studio_modes.py`, and started by the app as
`python modes_windows.py serve` in place of `start.ps1`.

The window stays outside. The server and every program it starts run in an AppContainer without a network capability:

    window -> 127.0.0.1:STUDIO_PORT -> `serve` (this file, outside) -> named pipe -> `inside` (this file, in the
    container) -> 127.0.0.1:<another port> -> the server in the same process

Windows drops a TCP connection between the container and the rest of the computer, so a named pipe joins the two. Its
access list names only this user and the container. The relay turns away programs of other accounts, carries bytes and
changes nothing in them; the server keeps the port of the window for its Host and Origin checks and only listens
somewhere else.

The Enterprise data lie in a VHDX with BitLocker below %ProgramData%, in a folder only administrators can change
(`enterprise-setup.ps1`). Two reasons: SYSTEM attaches this file, so a normal user must not be able to put another one
in its place, and neither may he change the scripts SYSTEM runs. The person unlocks it in Windows' own dialog.

Standard library only. Every call of Windows goes through `Host`, which the tests replace.
"""

import contextlib
import ctypes
import hashlib
import json
import os
import queue
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from collections import namedtuple
from pathlib import Path

BASE = Path(__file__).resolve().parent


def _guard():
    """`studio_server.guard_windows`, also in a process without site-packages (`model_worker.py` runs with -S)."""
    try:
        from studio_server import guard_windows

        return guard_windows
    except ImportError:
        import importlib.util

        for folder in (Path(sys.prefix) / "Lib/site-packages", BASE.parent / "server/src"):
            file = folder / "studio_server/guard_windows.py"
            if file.is_file():
                spec = importlib.util.spec_from_file_location("guard_windows", file)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return module
        raise


guard = _guard()
DWORD, BOOL, HANDLE, WSTR, PTR, SIZE_T = guard.DWORD, guard.BOOL, guard.HANDLE, guard.WSTR, guard.PTR, guard.SIZE_T
HRESULT, LARGE, WCHAR, P = guard.HRESULT, guard.LARGE, guard.WCHAR, guard.P

BACKUP_SUFFIX = ".vhdx"
own_password = True  # `bdeunlock.exe` asks for the passphrase; Studio never sees it

# One container for each task: the Enterprise server gets no right to the ordinary folders, and the other way round.
CONTAINERS = {"offline": "Cloudfree.Studio.Offline", "enterprise": "Cloudfree.Studio.Enterprise",
              "worker": "Cloudfree.Studio.Downloads"}
INTERNET_CLIENT = "S-1-15-3-1"  # the capability internetClient
ALL_APP_PACKAGES = "S-1-15-2-1"  # only read here, never granted
SYSTEM, ADMINS = "S-1-5-18", "S-1-5-32-544"
TRUSTED_INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
OWNER_RIGHTS = "S-1-3-4"
AUTHORITIES = (SYSTEM, ADMINS, TRUSTED_INSTALLER)

READ, MODIFY = 0x001200A9, 0x001301BF  # FILE_GENERIC_READ | EXECUTE; the same with WRITE and DELETE
INHERIT, INHERIT_ONLY, INHERITED = 0x3, 0x8, 0x10  # OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE; ...
# DELETE, FILE_DELETE_CHILD, WRITE_DAC, WRITE_OWNER, GENERIC_ALL, GENERIC_WRITE: enough to put something else in place
REPLACE = 0x500D0040
CHANGE = REPLACE | 0x116  # and FILE_WRITE_DATA, APPEND_DATA, WRITE_EA, WRITE_ATTRIBUTES
ALLOW_KINDS, DENY_KINDS = (0, 5, 9, 11), (1, 6, 10, 12)

LOCAL_APP_DATA = "f1b32785-6fba-4fcf-9d55-7b8e7f157091"
PROGRAM_DATA = "62ab5d82-fdc1-4dc3-a9dd-070d1d495d97"

LIMIT = 200  # connections at a time; a pipe has at most 255 instances
CHUNK = 65536
OPEN, END = b"open", bytes(4)  # the first bytes of a connection; a block of length 0 = this direction has ended
SETUP = "enterprise-setup.ps1"


class Problem(Exception):
    """A failure with a text of its own in the app. `studio_modes.py` puts its own class in this place."""

    def __init__(self, key, detail=""):
        super().__init__(key)
        self.key, self.detail = key, str(detail)


# ---- the Windows layer -----------------------------------------------------------------
class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", DWORD), ("lpSecurityDescriptor", PTR), ("bInheritHandle", BOOL)]


class SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [("AppContainerSid", PTR), ("Capabilities", P(guard.SID_AND_ATTRIBUTES)),
                ("CapabilityCount", DWORD), ("Reserved", DWORD)]


class STARTUPINFOEXW(ctypes.Structure):  # STARTUPINFOW and lpAttributeList
    _fields_ = [("cb", DWORD), ("lpReserved", PTR), ("lpDesktop", PTR), ("lpTitle", PTR),
                *((name, DWORD) for name in ("dwX", "dwY", "dwXSize", "dwYSize", "dwXCountChars", "dwYCountChars",
                                             "dwFillAttribute", "dwFlags")),
                ("wShowWindow", ctypes.c_uint16), ("cbReserved2", ctypes.c_uint16), ("lpReserved2", PTR),
                ("hStdInput", HANDLE), ("hStdOutput", HANDLE), ("hStdError", HANDLE), ("lpAttributeList", PTR)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", HANDLE), ("hThread", HANDLE), ("dwProcessId", DWORD), ("dwThreadId", DWORD)]


class JOB_BASIC(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", LARGE), ("PerJobUserTimeLimit", LARGE), ("LimitFlags", DWORD),
                ("MinimumWorkingSetSize", SIZE_T), ("MaximumWorkingSetSize", SIZE_T), ("ActiveProcessLimit", DWORD),
                ("Affinity", SIZE_T), ("PriorityClass", DWORD), ("SchedulingClass", DWORD)]


class JOB_EXTENDED(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOB_BASIC), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", SIZE_T),
                ("JobMemoryLimit", SIZE_T), ("PeakProcessMemoryUsed", SIZE_T), ("PeakJobMemoryUsed", SIZE_T)]


class TRUSTEE_W(ctypes.Structure):
    _fields_ = [("pMultipleTrustee", PTR), ("MultipleTrusteeOperation", ctypes.c_int), ("TrusteeForm", ctypes.c_int),
                ("TrusteeType", ctypes.c_int), ("pSid", PTR)]


class EXPLICIT_ACCESS_W(ctypes.Structure):
    _fields_ = [("grfAccessPermissions", DWORD), ("grfAccessMode", ctypes.c_int), ("grfInheritance", DWORD),
                ("Trustee", TRUSTEE_W)]


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", DWORD), ("fMask", DWORD), ("hwnd", HANDLE), ("lpVerb", WSTR), ("lpFile", WSTR),
                ("lpParameters", WSTR), ("lpDirectory", WSTR), ("nShow", ctypes.c_int), ("hInstApp", HANDLE),
                ("lpIDList", PTR), ("lpClass", WSTR), ("hkeyClass", HANDLE), ("dwHotKey", DWORD), ("hIcon", HANDLE),
                ("hProcess", HANDLE)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", DWORD), ("dwTime", DWORD)]


class WTSINFOEX_LEVEL1_W(ctypes.Structure):
    _fields_ = [("SessionId", DWORD), ("SessionState", ctypes.c_int), ("SessionFlags", ctypes.c_int32),
                ("WinStationName", WCHAR * 33), ("UserName", WCHAR * 21), ("DomainName", WCHAR * 18),
                *((name, LARGE) for name in ("LogonTime", "ConnectTime", "DisconnectTime", "LastInputTime", "CurrentTime")),
                *((name, DWORD) for name in ("IncomingBytes", "OutgoingBytes", "IncomingFrames", "OutgoingFrames",
                                             "IncomingCompressedBytes", "OutgoingCompressedBytes"))]


class WTSINFOEXW(ctypes.Structure):
    _fields_ = [("Level", DWORD), ("Data", WTSINFOEX_LEVEL1_W)]


EXTENDED_STARTUPINFO_PRESENT, CREATE_SUSPENDED, CREATE_UNICODE_ENVIRONMENT = 0x80000, 0x4, 0x400
CREATE_NO_WINDOW, CREATE_NEW_PROCESS_GROUP, STARTF_USESTDHANDLES = 0x08000000, 0x200, 0x100
ATTRIBUTE_HANDLE_LIST, ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020002, 0x00020009  # number | PROC_THREAD_ATTRIBUTE_INPUT
JOB_LIMITS, KILL_ON_JOB_CLOSE = 9, 0x2000  # JobObjectExtendedLimitInformation
SE_GROUP_ENABLED = 0x4
SE_FILE_OBJECT, OWNER_INFORMATION, DACL_INFORMATION = 1, 0x1, 0x4
GRANT_ACCESS, TRUSTEE_IS_SID = 1, 0
SDDL_REVISION = 1
PIPE_DUPLEX, FIRST_INSTANCE, REJECT_REMOTE = 0x3, 0x80000, 0x8
ERROR_SHARING_VIOLATION, ERROR_ALREADY_EXISTS, ERROR_CANCELLED, ERROR_NOT_SAME_DEVICE = 32, 183, 1223, 17
SEE_MASK_NOCLOSEPROCESS, SEE_MASK_NOASYNC = 0x40, 0x100
WTS_CURRENT_SESSION, WTS_SESSION_INFO_EX = 0xFFFFFFFF, 25
WTS_ACTIVE, SESSION_LOCKED, SESSION_UNLOCKED = 0, 0, 1

HOST_PROTOTYPES = {
    "kernel32": {
        **guard.PROTOTYPES["kernel32"],
        "InitializeProcThreadAttributeList": (BOOL, PTR, DWORD, DWORD, P(SIZE_T)),
        "UpdateProcThreadAttribute": (BOOL, PTR, DWORD, SIZE_T, PTR, SIZE_T, PTR, P(SIZE_T)),
        "DeleteProcThreadAttributeList": (None, PTR),
        "CreateProcessW": (BOOL, WSTR, PTR, PTR, PTR, BOOL, DWORD, PTR, WSTR, P(STARTUPINFOEXW), P(PROCESS_INFORMATION)),
        "ResumeThread": (DWORD, HANDLE),
        "QueryFullProcessImageNameW": (BOOL, HANDLE, DWORD, PTR, P(DWORD)),
        "GetProcessTimes": (BOOL, HANDLE, *[P(ctypes.c_uint64)] * 4),  # FILETIME, two DWORDs in this order
        "TerminateProcess": (BOOL, HANDLE, DWORD),
        "GetExitCodeProcess": (BOOL, HANDLE, P(DWORD)),
        "WaitForSingleObject": (DWORD, HANDLE, DWORD),
        "CreateJobObjectW": (HANDLE, PTR, WSTR),
        "SetInformationJobObject": (BOOL, HANDLE, ctypes.c_int, PTR, DWORD),
        "AssignProcessToJobObject": (BOOL, HANDLE, HANDLE),
        "TerminateJobObject": (BOOL, HANDLE, DWORD),
        "GetNamedPipeClientProcessId": (BOOL, HANDLE, P(DWORD)),
        "CreateDirectoryW": (BOOL, WSTR, P(SECURITY_ATTRIBUTES)),
        "CreateFileW": (HANDLE, WSTR, DWORD, DWORD, PTR, DWORD, DWORD, HANDLE),
        "SetFileTime": (BOOL, HANDLE, P(ctypes.c_uint64), PTR, PTR),
        "GetVolumeNameForVolumeMountPointW": (BOOL, WSTR, PTR, DWORD),
        "GetVolumeInformationW": (BOOL, WSTR, PTR, DWORD, PTR, PTR, PTR, PTR, DWORD),
        "GetTickCount": (DWORD,),
    },
    "advapi32": {
        **guard.PROTOTYPES["advapi32"],
        "ConvertStringSidToSidW": (BOOL, WSTR, P(PTR)),
        "ConvertStringSecurityDescriptorToSecurityDescriptorW": (BOOL, WSTR, DWORD, P(PTR), P(DWORD)),
        "GetNamedSecurityInfoW": (DWORD, WSTR, ctypes.c_int, DWORD, P(PTR), P(PTR), P(PTR), P(PTR), P(PTR)),
        "SetNamedSecurityInfoW": (DWORD, WSTR, ctypes.c_int, DWORD, PTR, PTR, PTR, PTR),
        "SetEntriesInAclW": (DWORD, DWORD, P(EXPLICIT_ACCESS_W), PTR, P(PTR)),
        "GetAce": (BOOL, PTR, DWORD, P(PTR)),
        "FreeSid": (PTR, PTR),
    },
    "iphlpapi": guard.PROTOTYPES["iphlpapi"],
    "userenv": {
        "CreateAppContainerProfile": (HRESULT, WSTR, WSTR, WSTR, PTR, DWORD, P(PTR)),
        "DeriveAppContainerSidFromAppContainerName": (HRESULT, WSTR, P(PTR)),
    },
    "wtsapi32": {
        "WTSQuerySessionInformationW": (BOOL, HANDLE, DWORD, ctypes.c_int, P(PTR), P(DWORD)),
        "WTSFreeMemory": (None, PTR),
    },
    "user32": {
        "GetLastInputInfo": (BOOL, P(LASTINPUTINFO)),
        "MessageBoxW": (ctypes.c_int, HANDLE, WSTR, WSTR, DWORD),
    },
    "shell32": {
        "SHGetKnownFolderPath": (HRESULT, PTR, DWORD, HANDLE, P(PTR)),
        "ShellExecuteExW": (BOOL, P(SHELLEXECUTEINFOW)),
    },
    "ole32": {"CoTaskMemFree": (None, PTR)},
}

Ace = namedtuple("Ace", "kind flags mask sid")
Security = namedtuple("Security", "owner aces")  # aces None = no access list at all: everybody may do everything


class Child:
    """A program in a container. It and everything it starts end when `close` is called or this process ends."""

    def __init__(self, host, process, pid, job):
        self.host, self.process, self.pid, self.job = host, process, pid, job

    def wait(self, seconds=None):
        """The exit code, or None if it still runs after `seconds`."""
        kernel = self.host.kernel32
        waited = kernel.WaitForSingleObject(self.process, guard.INFINITE if seconds is None else int(seconds * 1000))
        if waited == guard.WAIT_TIMEOUT:
            return None
        if waited:
            raise guard.failure("WaitForSingleObject", self.host.error())
        code = DWORD()
        self.host.check("GetExitCodeProcess", kernel.GetExitCodeProcess(self.process, ctypes.byref(code)))
        return code.value

    def kill(self):
        if self.job:
            self.host.kernel32.TerminateJobObject(self.job, 1)

    def close(self):
        self.kill()
        for name in ("process", "job"):
            handle = getattr(self, name)
            setattr(self, name, None)
            if handle:
                self.host.kernel32.CloseHandle(handle)


class Host(guard.Win32):
    """What only the outside may do. As thin as `Win32`: it calls Windows and decides nothing."""

    prototypes = HOST_PROTOTYPES

    # ---- names and folders
    def known_folder(self, name):
        out = PTR()
        code = self.shell32.SHGetKnownFolderPath(uuid.UUID(name).bytes_le, 0, None, ctypes.byref(out))
        try:
            if code:
                raise guard.failure("SHGetKnownFolderPath", code)
            return Path(ctypes.wstring_at(out.value))
        finally:
            self.ole32.CoTaskMemFree(out)

    def system(self, name):
        """A program of Windows. The folder comes from Windows, never from the environment."""
        return str(self.known_folder("1ac14e77-02e7-4e5d-b744-2eb1ae5198b7") / name)  # FOLDERID_System

    def edition(self):
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            return winreg.QueryValueEx(key, "EditionID")[0]

    def container_sid(self, name):
        """Create the container profile of this user, or read the SID of the one that exists. No administrator needed."""
        sid = PTR()
        code = self.userenv.CreateAppContainerProfile(name, "Cloudfree Studio", "Cloudfree Studio", None, 0, ctypes.byref(sid))
        if code & 0xFFFFFFFF == 0x80070000 | ERROR_ALREADY_EXISTS:
            code = self.userenv.DeriveAppContainerSidFromAppContainerName(name, ctypes.byref(sid))
        if code:
            raise guard.failure("CreateAppContainerProfile", code & 0xFFFFFFFF)
        try:
            return self.sid_text(sid)
        finally:
            self.advapi32.FreeSid(sid)

    # ---- access lists
    @contextlib.contextmanager
    def descriptor(self, sddl):
        """SECURITY_ATTRIBUTES from a text in SDDL."""
        out = PTR()
        self.check("ConvertStringSecurityDescriptor", self.advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, SDDL_REVISION, ctypes.byref(out), None))
        try:
            yield SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), out.value, False)
        finally:
            self.kernel32.LocalFree(out)

    @contextlib.contextmanager
    def sid(self, text):
        out = PTR()
        self.check("ConvertStringSidToSid", self.advapi32.ConvertStringSidToSidW(text, ctypes.byref(out)))
        try:
            yield out.value
        finally:
            self.kernel32.LocalFree(out)

    def security(self, path):
        owner, acl, descriptor = PTR(), PTR(), PTR()
        code = self.advapi32.GetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, OWNER_INFORMATION | DACL_INFORMATION,
                                                   ctypes.byref(owner), None, ctypes.byref(acl), None, ctypes.byref(descriptor))
        if code:
            raise guard.failure("GetNamedSecurityInfo", code)
        try:
            if not acl.value:
                return Security(self.sid_text(owner), None)
            aces = []
            for number in range(ctypes.c_uint16.from_address(acl.value + 4).value):  # ACL.AceCount
                entry = PTR()
                self.check("GetAce", self.advapi32.GetAce(acl, number, ctypes.byref(entry)))
                kind, flags = ctypes.c_uint8.from_address(entry.value).value, ctypes.c_uint8.from_address(entry.value + 1).value
                mask = DWORD.from_address(entry.value + 4).value
                # In these kinds the SID follows the mask. An object ACE (5, 6, 11, 12) never stands in a file system.
                name = self.sid_text(entry.value + 8) if kind in (0, 1, 9, 10) else None
                aces.append(Ace(kind, flags, mask, name))
            return Security(self.sid_text(owner), aces)
        finally:
            self.kernel32.LocalFree(descriptor)

    def grant(self, path, sid, mask):
        """Add one inheritable entry. Windows passes it on to everything that is already in the folder."""
        acl, new, descriptor = PTR(), PTR(), PTR()
        code = self.advapi32.GetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, DACL_INFORMATION, None, None,
                                                   ctypes.byref(acl), None, ctypes.byref(descriptor))
        if code:
            raise guard.failure("GetNamedSecurityInfo", code)
        try:
            if not acl.value:
                raise PermissionError(path)  # no access list: adding one entry would shut out everybody else
            with self.sid(sid) as pointer:
                entry = EXPLICIT_ACCESS_W(mask, GRANT_ACCESS, INHERIT, TRUSTEE_W(None, 0, TRUSTEE_IS_SID, 0, pointer))
                code = self.advapi32.SetEntriesInAclW(1, ctypes.byref(entry), acl, ctypes.byref(new))
            if code:
                raise guard.failure("SetEntriesInAcl", code)
            code = self.advapi32.SetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, DACL_INFORMATION, None, None, new, None)
            if code:
                raise guard.failure("SetNamedSecurityInfo", code)
        finally:
            for item in (new, descriptor):
                if item.value:
                    self.kernel32.LocalFree(item)

    def make_folder(self, path, sddl):
        """Create a folder with its access list in one step. False if something with this name exists."""
        with self.descriptor(sddl) as attributes:
            if self.kernel32.CreateDirectoryW(str(path), ctypes.byref(attributes)):
                return True
            if self.error() == ERROR_ALREADY_EXISTS:
                return False
            raise guard.failure("CreateDirectory", self.error())

    # ---- files and volumes
    def _open(self, path, access, share):
        handle = self.kernel32.CreateFileW(str(path), access, share, None, guard.OPEN_EXISTING, 0, None)
        if handle in (None, guard.INVALID_HANDLE):
            raise guard.failure("CreateFile", self.error())
        return handle

    def in_use(self, path):
        """True if another program or Windows itself holds the file. An attached VHDX is always in use."""
        try:
            handle = self._open(path, 0x80000000, 0)  # GENERIC_READ, shared with nobody
        except OSError as exc:
            if exc.winerror == ERROR_SHARING_VIOLATION:
                return True
            raise
        self.kernel32.CloseHandle(handle)
        return False

    def set_created(self, path, moment):
        stamp = ctypes.c_uint64(int((moment + 11644473600) * 10_000_000))
        handle = self._open(path, 0x100, 0x7)  # FILE_WRITE_ATTRIBUTES
        try:
            self.check("SetFileTime", self.kernel32.SetFileTime(handle, ctypes.byref(stamp), None, None))
        finally:
            self.kernel32.CloseHandle(handle)

    def drive(self, letter):
        return Path(f"{letter}:\\")

    def volume(self, mount):
        """The permanent name of the volume behind a drive letter, or None."""
        buffer = (WCHAR * 64)()
        if self.kernel32.GetVolumeNameForVolumeMountPointW(str(mount), buffer, 64):
            return guard.text_of(buffer)
        return None

    def readable(self, mount):
        """A locked BitLocker volume has no file system Windows could tell about."""
        return bool(self.kernel32.GetVolumeInformationW(str(mount), None, 0, None, None, None, None, 0))

    # ---- programs
    def run(self, name, *arguments, timeout=60):
        return subprocess.run([self.system(name), *arguments], capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=timeout, creationflags=CREATE_NO_WINDOW)

    def spawn(self, name, *arguments):
        return subprocess.Popen([self.system(name), *arguments])

    def elevate(self, name, parameters="", show=False):
        """Run a program of Windows as administrator and wait for it. The exit code, or None if the person refused."""
        info = SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(SHELLEXECUTEINFOW), fMask=SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC,
                                 lpVerb="runas", lpFile=self.system(name), lpParameters=parameters, nShow=int(show))
        if not self.shell32.ShellExecuteExW(ctypes.byref(info)):
            if self.error() == ERROR_CANCELLED:
                return None
            raise guard.failure("ShellExecuteEx", self.error())
        child = Child(self, info.hProcess, 0, None)
        try:
            return child.wait()
        finally:
            child.close()

    def _process(self, pid, ask):
        """`ask` with a handle that may only look at the process, or None if it is gone or belongs to somebody else."""
        handle = self.kernel32.OpenProcess(guard.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            return ask(handle)
        finally:
            self.kernel32.CloseHandle(handle)

    def image(self, pid):
        """The program file of a process, or ""."""
        def ask(handle):
            buffer, size = (WCHAR * 32768)(), DWORD(32768)
            good = self.kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
            return guard.text_of(buffer) if good else ""

        return self._process(pid, ask) or ""

    def started(self, pid):
        """When a process began, in Windows' own count, or None."""
        def ask(handle):
            times = [ctypes.c_uint64() for _ in range(4)]  # creation, exit, kernel, user
            return times[0].value if self.kernel32.GetProcessTimes(handle, *map(ctypes.byref, times)) else None

        return self._process(pid, ask)

    def terminate(self, pid):
        handle = self.kernel32.OpenProcess(0x1, False, pid)  # PROCESS_TERMINATE
        if handle:
            self.kernel32.TerminateProcess(handle, 1)
            self.kernel32.CloseHandle(handle)

    def start(self, command, env, cwd, container, capabilities, stdin, stdout, stderr):
        """Start a program in a container. It runs its first instruction only after the lock is proven."""
        import msvcrt

        kernel, sids, streams = self.kernel32, [], [msvcrt.get_osfhandle(fd) for fd in (stdin, stdout, stderr)]
        job = info = attributes = None
        with contextlib.ExitStack() as cleanup:
            nothing = os.open(os.devnull, os.O_RDWR)  # see `guard_windows.null_device`
            cleanup.callback(os.close, nothing)
            inherited = {*streams, msvcrt.get_osfhandle(nothing)}
            # Without these Windows starts nothing in a container (error 203). It puts its own values there.
            local = self.known_folder(LOCAL_APP_DATA)
            env = {"LOCALAPPDATA": str(local), "TEMP": str(local / "Temp"), "TMP": str(local / "Temp"), **env,
                   "STUDIO_NOTHING": str(msvcrt.get_osfhandle(nothing))}
            job = self.check("CreateJobObject", kernel.CreateJobObjectW(None, None))
            keep = cleanup.enter_context(contextlib.ExitStack())  # undone unless everything worked
            keep.callback(kernel.CloseHandle, job)
            limits = JOB_EXTENDED()
            limits.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE
            self.check("SetInformationJobObject", kernel.SetInformationJobObject(
                job, JOB_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)))

            sids = [cleanup.enter_context(self.sid(text)) for text in (container, *capabilities)]
            groups = (guard.SID_AND_ATTRIBUTES * max(len(capabilities), 1))()
            for number, sid in enumerate(sids[1:]):
                groups[number] = guard.SID_AND_ATTRIBUTES(sid, SE_GROUP_ENABLED)
            security = SECURITY_CAPABILITIES(sids[0], groups if capabilities else None, len(capabilities), 0)

            for handle in inherited:
                before = os.get_handle_inheritable(handle)
                os.set_handle_inheritable(handle, True)
                cleanup.callback(os.set_handle_inheritable, handle, before)
            handles = (HANDLE * len(inherited))(*inherited)  # a set: Windows refuses a list that names one twice

            size = SIZE_T()
            kernel.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
            attributes = ctypes.create_string_buffer(size.value)
            self.check("InitializeProcThreadAttributeList",
                       kernel.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size)))
            cleanup.callback(kernel.DeleteProcThreadAttributeList, attributes)
            for number, value in ((ATTRIBUTE_SECURITY_CAPABILITIES, security), (ATTRIBUTE_HANDLE_LIST, handles)):
                self.check("UpdateProcThreadAttribute", kernel.UpdateProcThreadAttribute(
                    attributes, 0, number, ctypes.byref(value), ctypes.sizeof(value), None, None))

            startup = STARTUPINFOEXW(cb=ctypes.sizeof(STARTUPINFOEXW), dwFlags=STARTF_USESTDHANDLES, hStdInput=streams[0],
                                     hStdOutput=streams[1], hStdError=streams[2], lpAttributeList=ctypes.addressof(attributes))
            info = PROCESS_INFORMATION()
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
            block = ctypes.create_unicode_buffer(environment_block(env))
            self.check("CreateProcess", kernel.CreateProcessW(
                command[0], line, None, None, True,
                CREATE_SUSPENDED | EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW,
                block, str(cwd), ctypes.byref(startup), ctypes.byref(info)))
            cleanup.callback(kernel.CloseHandle, info.hThread)
            keep.callback(kernel.CloseHandle, info.hProcess)
            keep.callback(kernel.TerminateProcess, info.hProcess, 1)  # also if it never got into the job
            self.check("AssignProcessToJobObject", kernel.AssignProcessToJobObject(job, info.hProcess))
            token = self.token(info.hProcess)
            if not token.container or token.sid != container or sorted(token.capabilities) != sorted(capabilities):
                raise PermissionError("The program did not start in its container")
            if kernel.ResumeThread(info.hThread) == 0xFFFFFFFF:
                raise guard.failure("ResumeThread", self.error())
            keep.pop_all()
        return Child(self, info.hProcess, info.dwProcessId, job)

    # ---- pipes, session, messages
    def create_pipe(self, name, sddl, first):
        """One instance of a named pipe, not yet connected."""
        with self.descriptor(sddl) as attributes:
            return guard.io().CreateNamedPipe(
                name, PIPE_DUPLEX | guard.FILE_FLAG_OVERLAPPED | (FIRST_INSTANCE if first else 0), REJECT_REMOTE,
                255, CHUNK, CHUNK, 0, ctypes.addressof(attributes))

    def pipe_client(self, handle):
        pid = DWORD()
        self.check("GetNamedPipeClientProcessId", self.kernel32.GetNamedPipeClientProcessId(handle, ctypes.byref(pid)))
        return pid.value

    def session(self):
        """(connection state, lock flag) of the session of this process."""
        out, size = PTR(), DWORD()
        self.check("WTSQuerySessionInformation", self.wtsapi32.WTSQuerySessionInformationW(
            None, WTS_CURRENT_SESSION, WTS_SESSION_INFO_EX, ctypes.byref(out), ctypes.byref(size)))
        try:
            info = WTSINFOEXW.from_address(out.value)
            if size.value < ctypes.sizeof(WTSINFOEXW) or info.Level != 1:
                raise guard.failure("WTSQuerySessionInformation", guard.ERROR_INSUFFICIENT_BUFFER)
            return info.Data.SessionState, info.Data.SessionFlags
        finally:
            self.wtsapi32.WTSFreeMemory(out)

    def idle_ticks(self):
        info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        self.check("GetLastInputInfo", self.user32.GetLastInputInfo(ctypes.byref(info)))
        return self.kernel32.GetTickCount() - info.dwTime & 0xFFFFFFFF  # both start again after 49.7 days

    def message(self, text):
        self.user32.MessageBoxW(None, text, "Cloudfree Studio", 0x10010)  # MB_ICONERROR | MB_SETFOREGROUND


def environment_block(env):
    """The variables as Windows wants them: sorted, each with a NUL, and one more at the end."""
    for key, value in env.items():
        if not key or "\0" in key + value or "=" in key[1:]:
            raise ValueError("environment")
    return "".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda item: item[0].upper())) + "\0"


_host = None


def host():
    """The Windows layer. Tests replace this function."""
    global _host
    if _host is None:
        _host = Host()
    return _host


# ---- places ----------------------------------------------------------------------------
def root():
    return host().known_folder(LOCAL_APP_DATA) / "Cloudfree Studio Enterprise"


def policy_path():
    """From Windows, not from %ProgramData%: whoever starts Studio must not choose another policy."""
    return host().known_folder(PROGRAM_DATA) / "Cloudfree Studio" / "policy.json"


def vault():
    return host().known_folder(PROGRAM_DATA) / "Cloudfree Studio" / "Enterprise" / host().user_sid() / "Workspace.vhdx"


def __getattr__(name):
    places = {"ROOT": root, "VAULT": vault, "POLICY": policy_path}
    if name in places:
        return places[name]()
    raise AttributeError(name)


# ---- who may change what ---------------------------------------------------------------
def rights(aces, trustees):
    """What the access list gives to everybody who is not in `trustees`. An entry that cannot be read counts as everything."""
    found = 0
    for ace in aces:
        if ace.flags & INHERIT_ONLY or ace.kind in DENY_KINDS or ace.sid in trustees:
            continue
        found |= ace.mask if ace.kind in ALLOW_KINDS and ace.sid else 0xFFFFFFFF
    return found


def is_link(path):
    """A symbolic link, a junction or another reparse point. FileNotFoundError if there is nothing."""
    info = os.lstat(path)
    return Path(path).is_symlink() or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def trusted(path):
    """False if the file does not exist. True if only administrators can change it. Else PermissionError.

    In the folders above, others may have the right to add something new (Windows gives it to everybody in
    %ProgramData%), but not to delete, rename or take over what is there.
    """
    path = Path(path)
    for item in [*reversed(path.parents), path]:
        try:
            link = is_link(item)
        except FileNotFoundError:
            return False
        if link:
            raise PermissionError(item)
        found = host().security(item)
        limit = CHANGE if item == path else REPLACE
        if found.owner not in AUTHORITIES or found.aces is None or rights(found.aces, (*AUTHORITIES, OWNER_RIGHTS)) & limit:
            raise PermissionError(item)
    return True


def secure_folder(path):
    """A folder for this user only. SYSTEM and administrators can always get in; hiding it from them would be a pretense."""
    path, user = Path(path), host().user_sid()
    host().make_folder(path, f"D:P(A;OICI;FA;;;{user})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)")
    private(path, (user,))


def private(path, others=()):
    if is_link(path) or not Path(path).is_dir():
        raise PermissionError(path)
    found, allowed = host().security(path), (*AUTHORITIES, *others)
    if found.owner not in allowed or found.aces is None or rights(found.aces, (*allowed, OWNER_RIGHTS)):
        raise PermissionError(path)


@contextlib.contextmanager
def lock(path):
    """Only one supervisor for each person. The lock ends with the process, however it ends."""
    import msvcrt

    with open(path, "ab") as stream:
        try:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise BlockingIOError(path) from exc
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def container(kind):
    try:
        return host().container_sid(CONTAINERS[kind])
    except OSError as exc:
        raise Problem("appcontainer", exc) from exc


def has(path, sid, mask):
    """The access list gives `sid` these rights in the folder itself and in everything new below it."""
    here = below = 0
    for ace in host().security(path).aces or ():
        if ace.kind == 0 and ace.sid == sid:
            here |= 0 if ace.flags & INHERIT_ONLY else specific(ace.mask)
            below |= specific(ace.mask) if ace.flags & INHERIT == INHERIT else 0
    return here & below & mask == mask


def specific(mask):
    """An entry that is only passed on often names generic rights (GENERIC_READ, _EXECUTE, _ALL)."""
    for generic, meaning in ((0x80000000, 0x00120089), (0x20000000, 0x001200A0), (0x10000000, 0x001F01FF)):
        mask |= meaning if mask & generic else 0
    return mask


def folders_below(folder):
    """Every folder below `folder`. Raises Problem at a link or junction: it would lead the rights out of the folder."""
    pending, found = [Path(folder)], []
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.is_symlink() or entry.is_junction():
                    raise Problem("folder", entry.path)
                if entry.is_dir(follow_symlinks=False) and entry.name not in ("System Volume Information", "$RECYCLE.BIN"):
                    found.append(Path(entry.path))
                    pending.append(found[-1])
    return found


def allow(folder, sid, mask, whole_drive=False):
    """Give a container its rights in one folder of Studio and everything below.

    The access list itself remembers it, so programs are touched only once. Data folders are done at each start:
    a file that was moved in from another folder keeps its old list until then.
    """
    folder = Path(folder)
    if is_link(folder) or guard.is_drive(folder) and not whole_drive or folder in (Path.home(), *Path.home().parents):
        raise Problem("folder", folder)
    try:
        # Programs: done before, or below Program Files, where Windows gives this to every container.
        # The encrypted drive: `enterprise-setup.ps1` did it when the drive was still empty.
        names = (sid, ALL_APP_PACKAGES) if mask == READ else (sid,)
        if (mask == READ or whole_drive) and any(has(folder, name, mask) for name in names):
            return
        below = folders_below(folder)
        # Python gives every folder it makes with mode 0o700 a list of its own that takes nothing from above
        # (since 3.12.4, also in `tempfile`), so one entry at the top is not enough.
        for item in (folder, *below):
            if item == folder or not has(item, sid, mask):
                host().grant(item, sid, mask)
        if not has(folder, sid, mask):
            raise PermissionError(folder)
    except OSError as exc:
        raise Problem("appcontainer", f"{folder}: {exc}") from exc


def programs():
    """The folders with Studio's own programs, without those inside another one."""
    found = {BASE, Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve(), Path(guard.__file__).resolve().parents[1]}
    return sorted(p for p in found if not any(p != other and p.is_relative_to(other) for other in found))


def data_folders(home):
    """The folders the server works in, as the server itself finds them. Offline they can be anywhere."""
    from studio_server import config

    st = config.load_settings(home=home)
    found = {Path(home): MODIFY}
    for folder in (st.models_dir, st.engine_models_dir, st.engine_root, st.model_dir):
        folder = Path(folder)
        if folder.is_dir() and not folder.is_relative_to(home):
            found[folder] = MODIFY
    if os.environ.get("STUDIO_ENGINE_BIN"):
        folder = Path(os.environ["STUDIO_ENGINE_BIN"]).parent
        if not any(folder.is_relative_to(other) for other in found):
            found[folder] = READ
    return found


# ---- supervisor: before and after the window -------------------------------------------
def require_bitlocker():
    """Windows Home can open a BitLocker volume, but not create one."""
    try:
        edition = host().edition()
        tools = [host().system(name) for name in ("bdeunlock.exe", r"WindowsPowerShell\v1.0\Modules\BitLocker\BitLocker.psd1")]
    except OSError as exc:
        raise Problem("bitlocker", exc) from exc
    if edition.lower().startswith("core") or not all(os.path.isfile(tool) for tool in tools):
        raise Problem("bitlocker", edition)


def prepare(mode):
    if mode == "standard":
        return
    container(mode)
    if mode == "enterprise":
        require_bitlocker()


def command(app, mode):
    return [str(app)]


def popen_options():
    return {"creationflags": CREATE_NEW_PROCESS_GROUP}


def session_id(process):
    return process.pid


# What programs of Windows, the window (WebView2) and the graphics drivers need. In Offline and Enterprise
# the app starts with nothing else.
VARIABLES = (
    "ALLUSERSPROFILE", "APPDATA", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432", "COMPUTERNAME",
    "DRIVERDATA", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "NUMBER_OF_PROCESSORS", "OS", "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_ARCHITEW6432", "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL", "PROCESSOR_REVISION", "PROGRAMDATA", "PROGRAMFILES",
    "PROGRAMFILES(X86)", "PROGRAMW6432", "PUBLIC", "SESSIONNAME", "USERDOMAIN", "USERNAME", "USERPROFILE",
    "CUDA_DEVICE_ORDER", "CUDA_VISIBLE_DEVICES", "CUDA_CACHE_DISABLE", "GGML_VK_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES",
)


def system_environment():
    """What every program needs, with the folders as Windows itself names them. PATH has only folders of Windows."""
    system = str(Path(host().system("cmd.exe")).parent)
    windows = str(Path(system).parent)
    return {"SYSTEMROOT": windows, "WINDIR": windows, "SYSTEMDRIVE": windows[:2], "COMSPEC": host().system("cmd.exe"),
            "PATHEXT": ".COM;.EXE;.BAT;.CMD",
            "PATH": ";".join((system, windows, host().system("Wbem"), host().system(r"WindowsPowerShell\v1.0")))}


def environment(mode, home, tmp):
    env = dict.fromkeys(("TEMP", "TMP", "TMPDIR"), str(tmp))
    if mode == "standard":  # the supervisor hands on everything else as it is, with the person's PATH and proxy
        return env
    found = {k.upper(): v for k, v in os.environ.items()}
    env.update({k: found[k] for k in VARIABLES if k in found} | system_environment())
    env.update(HF_HOME=str(Path(tmp) / "hf"), XDG_CACHE_HOME=str(Path(tmp) / "cache"))
    return env


def family(session):
    """The programs the window started. Windows gives the number of a process to somebody else later and never says so,
    so only what began after the window counts. (The window's own number stays taken while we hold its handle.)"""
    api = host()
    begin = api.started(session)
    if begin is None:
        return set()
    return {pid for pid in guard.tree(session, api.processes()) - {session} if (api.started(pid) or 0) >= begin}


def ours(pid):
    """A program from Studio's own folders."""
    image = host().image(pid).lower()
    return any(image.startswith(str(folder).lower().rstrip("\\") + "\\") for folder in programs())


def kill(process):
    """End a window that no longer reacts, and what it started: that may still hold the other end of its output."""
    children = family(process.pid)
    process.kill()
    for pid in children:
        if ours(pid) or host().image(pid).lower().endswith("\\msedgewebview2.exe"):
            host().terminate(pid)


def leftovers(session, mount=None):
    """Programs that outlived the window: started by it, in one of Studio's containers, or running from the volume.

    A page that the person opened in the browser from Studio is also a child of the window. It stays.
    """
    api, found, sids = host(), [], set()
    with contextlib.suppress(Problem):  # without a container there is no program in one
        sids = {container(kind) for kind in ("offline", "enterprise")}
    children = family(session) if session else set()
    volume = str(mount).lower().rstrip("\\") + "\\" if mount else None
    for item in api.processes():
        if item.pid == os.getpid() or item.pid <= 4:
            continue
        if (api.package_sid(item.pid) in sids or volume and api.image(item.pid).lower().startswith(volume)
                or item.pid in children and ours(item.pid)):
            found.append(item.pid)
    return found


def stop_leftovers(session, mount=None):
    """Give them a moment to end by themselves, then end them."""
    end = time.monotonic() + GRACE
    while (pids := leftovers(session, mount)) and time.monotonic() < end:
        time.sleep(0.2)
    for pid in pids:
        host().terminate(pid)
    end = time.monotonic() + 2
    while pids and time.monotonic() < end and (pids := leftovers(session, mount)):
        time.sleep(0.2)


GRACE = 8  # seconds


def authorize():
    """Windows' own prompt for an administrator. `fltmc` only lists something, and works only with these rights:
    so the answer is right even where the prompt is switched off."""
    try:
        return host().elevate("fltmc.exe") == 0
    except OSError:
        return False


def locked():
    """True if the screen is locked or this session is not the one in front. None if Windows does not say."""
    try:
        state, flag = host().session()
    except OSError:
        return None
    if state != WTS_ACTIVE or flag == SESSION_LOCKED:
        return True
    return False if flag == SESSION_UNLOCKED else None


def idle_seconds():
    try:
        return host().idle_ticks() / 1000
    except OSError:
        return None


def message(text):
    host().message(text)


def to_trash(path):
    """Never deletes. The workspace is too big for the Recycle Bin: it goes to a folder next to the state of the modes."""
    path = Path(path)
    if path.is_relative_to(vault().parent):
        folder = root() / ".trash"
        folder.mkdir(exist_ok=True)
        # On the same drive this is only a new name. The person may take this file away, but put none in its place.
        target = folder / f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}{path.suffix}"
        try:
            os.rename(path, target)
        except OSError as exc:
            if getattr(exc, "winerror", None) != ERROR_NOT_SAME_DEVICE:
                raise
            move_far(path, target)
        return
    from studio_server import platform_support

    platform_support.move_to_trash(path)


def move_far(path, target):
    """To another drive: the original goes only when the copy is complete."""
    try:
        copy(path, target)
        if fingerprint(path) != fingerprint(target):
            raise OSError(f"The copy is not the same: {target}")
    except BaseException:
        target.unlink(missing_ok=True)  # only the unfinished copy
        raise
    path.unlink()


def created(path):
    """The first day of the content. `copy` and a restore keep it."""
    return os.stat(path).st_birthtime


def copy(source, target):
    shutil.copyfile(source, target)
    host().set_created(target, created(source))


def valid(path):
    """Looks like a workspace: a VHDX that stands on its own. One that names a parent file would make Windows open that, too."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("rb") as stream:
            return stream.read(8) == b"vhdxfile" and closed_properly(stream) and has_parent(stream) is False
    except (OSError, struct.error):
        return False


# [MS-VHDX]: two copies of the header, each with a CRC-32C. The valid one with the higher sequence number counts.
HEADERS = (0x10000, 0x20000)


def crc32c(data):
    value = 0xFFFFFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = value >> 1 ^ (0x82F63B78 if value & 1 else 0)
    return value ^ 0xFFFFFFFF


def closed_properly(stream):
    """False if a log is waiting. Windows would write it into the file first, and it can add the name of a parent.

    Windows empties the log when it closes a virtual disk, so a finished backup never has one.
    """
    found = []
    for offset in HEADERS:
        stream.seek(offset)
        header = stream.read(4096)
        mark, checksum, number = struct.unpack_from("<4sIQ", header)
        if len(header) == 4096 and mark == b"head" and checksum == crc32c(header[:4] + bytes(4) + header[8:]):
            found.append((number, header[48:64] == bytes(16)))  # LogGuid
    newest = max((number for number, _ in found), default=None)
    return bool(found) and all(empty for number, empty in found if number == newest)


# [MS-VHDX]: two copies of the region table, an entry in it leads to the metadata, an entry there to the file parameters.
REGION_TABLES = (0x30000, 0x40000)
METADATA_REGION = uuid.UUID("8b7ca206-4790-4b9a-b8fe-575f050f886e").bytes_le
FILE_PARAMETERS = uuid.UUID("caa16737-fa36-4d43-b3b6-33f0aa44e76b").bytes_le


def has_parent(stream):
    """True if one of the two tables says so, None if neither can be read."""
    def read(offset, form):
        stream.seek(offset)
        return struct.unpack(form, stream.read(struct.calcsize(form)))

    answer = None
    for table in REGION_TABLES:
        mark, _, count, _ = read(table, "<4sIII")
        if mark != b"regi" or count > 2047:
            continue
        for number in range(count):
            region, start, _, _ = read(table + 16 + 32 * number, "<16sQII")
            if region != METADATA_REGION:
                continue
            mark, _, items = read(start, "<8sHH")
            for item in range(items if mark == b"metadata" else 0):
                name, offset, _, _, _ = read(start + 32 + 32 * item, "<16sIIII")
                if name == FILE_PARAMETERS:
                    answer = bool(answer or read(start + offset, "<II")[1] & 2)
    return answer


def fingerprint(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


# ---- Enterprise: the volume ------------------------------------------------------------
def german():
    return (os.environ.get("CLOUDFREE_LANG") or os.environ.get("LANG", "")).startswith("de")


def setup(action, source=None):
    """`enterprise-setup.ps1` as administrator, in a window of its own. False if the person refused."""
    script, sid = BASE / SETUP, host().user_sid()
    try:
        if not trusted(script):  # an administrator is about to start it
            raise Problem("program", script)
    except PermissionError as exc:
        raise Problem("program", exc) from exc
    line = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Action", action, "-UserSid", sid,
            "-ContainerSid", container("enterprise"), "-Language", "de" if german() else "en"]
    if source:
        line += ["-Source", str(source)]
    try:
        code = host().elevate(r"WindowsPowerShell\v1.0\powershell.exe", subprocess.list2cmdline(line), show=True)
    except OSError as exc:
        raise Problem("setup", exc) from exc
    if code in (None, 2, 0xC000013A):  # refused, cancelled, or the window was closed
        return False
    if code == 4:
        raise Problem("bitlocker")
    if code:
        raise Problem("copy" if action == "Restore" else "create", f"{SETUP}: {code}")
    return True


def read_state(folder):
    """What the last task of SYSTEM wrote. Only administrators can write this file."""
    file = folder / "state.json"
    for _ in range(20):
        try:
            if not trusted(file):
                return None
            state = json.loads(file.read_text(encoding="utf-8-sig"))
            return state if isinstance(state, dict) and type(state.get("seq")) is int else None
        except (ValueError, FileNotFoundError):
            time.sleep(0.05)  # it is being replaced right now
        except PermissionError as exc:
            raise Problem("folder", exc) from exc
    return None


def task(image, name, seconds=90):
    """Run one of the fixed tasks and return what it wrote. It takes no input from us."""
    folder = image.parent
    before = (read_state(folder) or {"seq": 0})["seq"]
    started = host().run("schtasks.exe", "/Run", "/TN", rf"\Cloudfree Studio\{name}-{host().user_sid()}")
    if started.returncode:
        raise Problem("setup", (started.stderr or started.stdout).decode(errors="replace").strip())
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        state = read_state(folder)
        if state and state["seq"] > before and state.get("action") == name:
            return state
        time.sleep(0.2)
    raise Problem("volume", name)


def refuse(text):
    return subprocess.CalledProcessError(1, [str(vault())], stderr=text.encode())


def attach(image, password=None):
    """Attach the workspace and let Windows ask for the passphrase. None if the person cancelled.

    Studio goes on only if SYSTEM itself reports a volume that is encrypted, protected and unlocked.
    """
    image = Path(image)
    require_bitlocker()
    if not image.exists() and not setup("Create"):
        return None
    try:
        state = task(image, "Attach")
    except Problem as exc:
        if exc.key != "setup" or not setup("Create"):  # an existing workspace is only registered again
            raise
        state = task(image, "Attach")
    try:
        if not state.get("ok"):
            raise refuse(state.get("error") or "Attach")
        mount = host().drive(state["letter"])
        if not ask_to_unlock(mount):
            # Unlocked, and still not readable: a backup from another account. SYSTEM must not change the rights in it:
            # it would walk through folders whose links the person controls.
            if task(image, "Attach").get("lock") == "Unlocked":
                raise Problem("account")
            detach(image, force=True)
            return None
        now = task(image, "Attach")  # attached already: this only looks again, now at the unlocked volume
        verify(now, state, mount)
        ready(mount)
        return mount
    except BaseException:
        with contextlib.suppress(Problem, OSError):  # the first failure is the one to report; the caller looks again
            detach(image, force=True)
        raise


def verify(state, first, mount):
    wanted = {"ok": True, "lock": "Unlocked", "protection": "On", "method": "XtsAes256", "status": "FullyEncrypted"}
    for key, value in wanted.items():
        if state.get(key) != value:
            raise refuse(f"{key}: {state.get(key)} {state.get('error') or ''}".strip())
    if any(state.get(k) != first.get(k) for k in ("letter", "volume")) or host().volume(mount) != state["volume"]:
        raise refuse(f"volume: {mount}")


def ask_to_unlock(mount, pause=0.3, grace=3):
    """Windows' own dialog. True as soon as the volume can be read, False when the dialog is gone and it cannot."""
    if host().readable(mount):
        return True
    dialog, gone = host().spawn("bdeunlock.exe", str(mount)[:2]), None
    while not host().readable(mount):
        shown = dialog.poll() is None or any(p.name.lower() == "bdeunlock.exe" for p in host().processes())
        gone = None if shown else gone or time.monotonic()
        if gone and time.monotonic() - gone > grace:
            return False
        time.sleep(pause)
    return True


def mounted(image):
    """(volume, drive) of an attached file, or None. Two signs, and one is enough: Windows holds the file,
    or the volume that SYSTEM reported last is still there."""
    image = Path(image)
    if not image.exists():
        return None
    state = {}
    if image == vault():
        with contextlib.suppress(Problem):
            state = read_state(image.parent) or {}
    if state.get("volume") and state.get("letter"):
        mount = host().drive(state["letter"])
        if host().volume(mount) == state["volume"]:
            return state["volume"], mount
    for _ in range(5):  # a virus scanner holds a file only for a moment
        if not host().in_use(image):
            return None
        time.sleep(0.2)
    return str(image), None


def detach(image, force=False):
    """Lock and detach through SYSTEM's task. True only if the file is really free again.

    Without `force` an open file on the volume makes the task fail, and nothing changes.
    """
    try:
        task(image, "Eject" if force else "Detach")
    except (Problem, OSError, subprocess.SubprocessError) as exc:
        if mounted(image) is None:
            return True
        # One key for all of it: the supervisor goes on in no other mode after this one.
        raise Problem("volume", getattr(exc, "detail", exc)) from exc
    return mounted(image) is None


def keepers(image):
    return []  # the key is in Windows itself, not in a program that could stay behind


def wrong_passphrase(exc):
    return False  # Windows asks again by itself


def restore(image, source):
    """Put a backup in place, as administrator; the script compares the copy. Returns the replaced workspace, or None."""
    image, before = Path(image), set()
    if image.parent.is_dir():
        before = set(image.parent.glob("Replaced-*.vhdx"))
    if not setup("Restore", source):
        raise Problem("setup")
    return next(iter(sorted(set(image.parent.glob("Replaced-*.vhdx")) - before)), None)


def ready(home):
    """Is `home` the unlocked workspace, encrypted as it should be and open to nobody else?"""
    found = mounted(vault())
    state = read_state(vault().parent) or {}
    good = found and found[1] == Path(home) and host().readable(home)
    if not good or (state.get("lock"), state.get("protection"), state.get("method")) != ("Unlocked", "On", "XtsAes256"):
        raise PermissionError(f"Not the encrypted workspace: {home}")
    private(home, (host().user_sid(), container("enterprise")))


# ---- if the supervisor is killed -------------------------------------------------------
APP_ENDS = 20  # seconds for the window to end by itself after the supervisor is gone
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


@contextlib.contextmanager
def guardian(image, lock):
    """While the workspace is open, a second process waits for the end of this one.

    It holds the other end of a pipe. Gives a function that sends it a byte, for the time when the workspace is
    closed: then it ends and does nothing. If the pipe breaks without one, the supervisor was killed or could not close
    the workspace, and `guard_volume` does it. Without this process the workspace stays closed, so a failure here is a
    Problem.
    """
    command = [sys.executable, "-IB", str(BASE / "modes_windows.py"), "guard", str(image), str(lock)]
    options = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=BASE)
    flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    try:
        try:  # out of a job that would end it together with the supervisor
            helper = subprocess.Popen(command, creationflags=flags | CREATE_BREAKAWAY_FROM_JOB, **options)
        except PermissionError:  # that job does not let anybody go
            helper = subprocess.Popen(command, creationflags=flags, **options)
    except OSError as exc:
        raise Problem("volume", exc) from exc
    try:
        with helper.stdout as answer:
            if answer.read(1) != b"r":  # it did not start properly
                raise Problem("volume", "guard")

        def closed():
            with contextlib.suppress(OSError):
                helper.stdin.write(b"q")
                helper.stdin.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                helper.wait(5)

        yield closed
    finally:
        with contextlib.suppress(OSError):
            helper.stdin.close()


def windows_of_the_app():
    """The window of Studio and its dialogs. There is only one supervisor for each person, so they are all ours."""
    app = os.environ.get("CLOUDFREE_APP_BINARY", "").lower()
    return [item.pid for item in host().processes() if app and host().image(item.pid).lower() == app]


def guard_volume(image, lock_file, channel):
    """The other process of `guardian`."""
    if channel.read(1):
        return 0
    held = lock(lock_file)
    for _ in range(25):  # Windows gives up the lock of a killed process a moment later
        try:
            held.__enter__()
            break
        except BlockingIOError:
            held = lock(lock_file)
            time.sleep(0.2)
    else:
        return 0  # a new supervisor runs. It closes what it finds open
    try:
        try:
            found = mounted(image)
        except (Problem, OSError):  # not clear: treat it as open
            found = str(image), None
        if not found:
            return 0
        end = time.monotonic() + APP_ENDS
        while (windows_of_the_app() or leftovers(None, found[1])) and time.monotonic() < end:
            time.sleep(0.2)
        for pid in windows_of_the_app():  # it still shows what was in the workspace
            host().terminate(pid)
        stop_leftovers(None, found[1])
        for force in (False, True, True, True):
            with contextlib.suppress(Problem, OSError):
                if detach(image, force):
                    return 0
            time.sleep(1)
        message("Studio wurde unerwartet beendet und der verschl\u00fcsselte Arbeitsbereich ist noch offen. Starte Windows neu."
                if german() else "Studio ended unexpectedly and the encrypted workspace is still open. Restart Windows.")
        return 1
    finally:
        held.__exit__(None, None, None)


# ---- named pipes, outside --------------------------------------------------------------
def pipe_rights(sid):
    """This user and one container, nobody else. The label lets a program with low integrity write, if it is on the list."""
    return f"D:P(A;;FA;;;{host().user_sid()})(A;;{guard.PIPE_CLIENT:#x};;;{sid})S:(ML;;NW;;;LW)"


class Listener:
    """Waits for programs of one container on a named pipe. `accept` returns the connection (`guard.Pipe`)."""

    def __init__(self, sid, name=None):
        self.sid, self.address = sid, name or r"\\.\pipe\cloudfree-studio-" + secrets.token_hex(16)
        self.api, self.sddl, self.timeout, self.waiting = guard.io(), pipe_rights(sid), None, None
        self.instance = host().create_pipe(self.address, self.sddl, first=True)

    def settimeout(self, seconds):
        self.timeout = seconds

    def accept(self):
        end = None if self.timeout is None else time.monotonic() + self.timeout
        while True:
            if self.instance is None:
                raise OSError("closed")
            good = False
            try:
                if self.waiting is None:
                    self.waiting = self.api.ConnectNamedPipe(self.instance, overlapped=True)
                left = guard.INFINITE if end is None else max(0, int((end - time.monotonic()) * 1000))
                if self.api.WaitForMultipleObjects([self.waiting.event], False, left) == guard.WAIT_TIMEOUT:
                    raise TimeoutError("timed out")  # the pipe keeps waiting until the next call
                self.waiting.GetOverlappedResult(True)
                good = host().package_sid(host().pipe_client(self.instance)) == self.sid
            except OSError as exc:
                if getattr(exc, "winerror", None) not in guard.ENDED:  # ENDED: the other side came and went
                    raise
            # The next instance before this one can close: the name must never be free for another program.
            handle, self.waiting, self.instance = self.instance, None, None
            try:
                self.instance = host().create_pipe(self.address, self.sddl, first=False)
            except OSError:
                self.api.CloseHandle(handle)
                raise
            if good:
                return guard.Pipe(handle)
            self.api.CloseHandle(handle)

    def close(self):
        if self.waiting is not None:
            self.waiting.cancel()
            with contextlib.suppress(OSError):
                self.waiting.GetOverlappedResult(True)
            self.waiting = None
        if self.instance is not None:
            self.api.CloseHandle(self.instance)
            self.instance = None


def listen(home):
    """The service for approved downloads (Enterprise): (address, listener)."""
    listener = Listener(container("enterprise"))
    return listener.address, listener


def run_worker(command, env, connection, stdin_bytes, stop):
    """One download in a container of its own, which may reach the internet and has no right to any data of Studio.

    Its output goes to `connection` as it comes. Returns the exit code; 1 if it was stopped.
    """
    sid = container("worker")
    for folder in programs():
        allow(folder, sid, READ)
    with contextlib.ExitStack() as cleanup:
        opened = set()

        def end(fd):
            if fd in opened:  # a closed number may already belong to somebody else
                opened.remove(fd)
                os.close(fd)

        def pipe():
            ends = os.pipe()
            opened.update(ends)
            for fd in ends:
                cleanup.callback(end, fd)
            return ends

        (inside_in, give), (take, inside_out) = pipe(), pipe()
        errors = os.open(os.devnull, os.O_WRONLY)
        cleanup.callback(os.close, errors)
        child = host().start(command, {**env, **system_environment()}, BASE, sid, [INTERNET_CLIENT], inside_in, inside_out, errors)
        cleanup.callback(child.close)
        end(inside_in)
        end(inside_out)
        finished = threading.Event()

        def watch():
            while not finished.wait(0.25):
                if stop.is_set():
                    child.kill()

        threading.Thread(target=watch, daemon=True).start()
        try:
            os.write(give, stdin_bytes)  # far smaller than the buffer of a pipe
            end(give)
            connection.settimeout(None)
            while data := os.read(take, CHUNK):
                connection.sendall(data)
            code = child.wait(30)
            return 1 if code is None or stop.is_set() else code
        except OSError:
            child.kill()  # Studio went away or paused the download
            return 1
        finally:
            finished.set()


def ca_file():
    """The certificates that came with Studio, for a caller that does not want those of Windows."""
    file = Path(guard.__file__).resolve().parents[1] / "certifi/cacert.pem"
    return str(file) if file.is_file() else None


def isolate_worker():
    """The worker is locked in from outside, before its first instruction. This only makes sure of it."""
    token = guard.win32().token()
    if not token.container or token.capabilities != [INTERNET_CLIENT]:
        raise PermissionError("Unable to isolate worker")


# ---- the relay -------------------------------------------------------------------------
def exactly(pipe, size):
    data = bytearray()
    while len(data) < size:
        part = pipe.recv(size - len(data))
        if not part:
            raise ConnectionResetError("The other side is gone")
        data += part
    return bytes(data)


def reset(sock):
    """End a connection so that the other side sees a failure and not a normal end."""
    with contextlib.suppress(OSError):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, (1).to_bytes(2 if os.name == "nt" else 4, "little")
                        + bytes(2 if os.name == "nt" else 4))
    with contextlib.suppress(OSError):
        sock.shutdown(socket.SHUT_RD)  # wakes a waiting `recv`, but tells the other side nothing yet
    sock.close()


def join(sock, pipe):
    """Carry bytes both ways until both directions have ended. Each direction ends for itself, as with TCP.

    A pipe cannot be closed for one direction only, so every block has its length in front, and 0 means the end.
    """
    def broken():
        pipe.abort()
        reset(sock)

    def out():
        try:
            while data := sock.recv(CHUNK):
                pipe.sendall(len(data).to_bytes(4, "big") + data)
            pipe.sendall(END)
        except OSError:
            broken()

    def back():
        try:
            while size := int.from_bytes(exactly(pipe, 4), "big"):
                if size > CHUNK:
                    raise ConnectionResetError("Wrong block")
                sock.sendall(exactly(pipe, size))
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            broken()

    try:
        sock.settimeout(None)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        other = threading.Thread(target=out, daemon=True)
        other.start()
        back()
        other.join()
    finally:
        sock.close()
        pipe.close()


class Counter:
    """How many connections are open, to let the last answers out before the process ends."""

    def __init__(self):
        self.state, self.open = threading.Condition(), 0

    def __enter__(self):
        with self.state:
            self.open += 1

    def __exit__(self, *_):
        with self.state:
            self.open -= 1
            self.state.notify_all()

    def drain(self, seconds=2):
        with self.state:
            return self.state.wait_for(lambda: not self.open, seconds)


class Outside:
    """The window's port. Each TCP connection of the person's account gets a pipe that a waiting thread inside has
    already opened."""

    def __init__(self, sock, listener):
        self.sock, self.listener, self.idle = sock, listener, queue.Queue(16)
        self.active, self.free, self.failed = Counter(), threading.BoundedSemaphore(LIMIT), None
        for work in (self._gather, self._accept):
            threading.Thread(target=self._guarded, args=(work,), daemon=True).start()

    def _guarded(self, work):
        try:
            work()
        except Exception as exc:  # noqa: BLE001 - `run_server` ends the server: without a relay it cannot be reached
            self.failed = exc

    def _gather(self):
        while True:
            self.idle.put(self.listener.accept())

    def _accept(self):
        while True:
            self.free.acquire()
            try:
                sock = self.sock.accept()[0]
            except BaseException:
                self.free.release()
                raise
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _own(self, sock):
        """The program at the other end runs in the account of the person. The server in the container cannot see that.
        No answer is a no: without this list the server ends as well, see `answer`."""
        try:
            address, port = sock.getpeername()
            return guard.own_client(host(), guard.ipaddress.ip_address(address), port, self.sock.getsockname()[1])
        except Exception:  # noqa: BLE001
            return False

    def _serve(self, sock):
        try:
            if not self._own(sock):
                return reset(sock)
            with self.active:
                while True:
                    pipe = self.idle.get(timeout=30)
                    try:
                        pipe.sendall(OPEN)
                        break
                    except OSError:
                        pipe.close()  # the thread behind it is gone
                join(sock, pipe)
        except queue.Empty:
            reset(sock)
        finally:
            self.free.release()


class Inside:
    """Holds a few open pipes ready and joins each one that is used to the server in this container."""

    def __init__(self, name, port, spare=4, connect=None):
        self.name, self.port, self.active = name, port, Counter()
        self.connect = connect or (lambda: guard.connect_pipe(name, 30))
        for _ in range(spare):
            self._start()

    def _start(self):
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            pipe = self.connect()
        except OSError as exc:
            print(f"Relay closed: {exc}", file=sys.stderr, flush=True)
            return  # `serve` is gone; the job ends this process, too
        try:
            first = exactly(pipe, len(OPEN))
        except OSError:
            first = b""
            time.sleep(0.1)  # refused or dropped: do not ask again without a pause
        self._start()  # the next one waits, whatever becomes of this one
        with self.active:
            try:
                if first != OPEN:
                    raise ConnectionResetError
                sock = socket.create_connection(("127.0.0.1", self.port()), timeout=10)
            except OSError:
                pipe.close()  # the server does not listen yet
                return
            join(sock, pipe)


# ---- `serve`, outside ------------------------------------------------------------------
REFUSED = 78  # the server did not start; the same number in studio_modes.py, modes_linux.py and the app
CHECKED = ("STUDIO_POLICY_CHECKED", "STUDIO_VAULT_CHECKED", "STUDIO_OUTSIDE_PORT", "STUDIO_INSIDE")


def verified_policy(mode):
    """The container cannot read the policy of the computer, so this side checks it. Raises if anything is wrong."""
    if str(BASE) not in sys.path:
        sys.path.insert(0, str(BASE))
    import studio_modes

    studio_modes.verify_policy(mode, json.loads(os.environ.get("STUDIO_POLICY") or "{}"))


def signed(code):
    return code - (1 << 32) if code >= 1 << 31 else code


def connections(child):
    """(number of its processes, their connections that leave this computer), as the server asks for it every two seconds."""
    ids = set(host().job_processes(child.job))  # also finds a program whose parent has ended
    return len(ids), [{"pid": s.pid, "protocol": s.protocol} for s in host().connections() if s.pid in ids and guard.leaves(s)]


def answer(listener, child):
    """Tell the server in the container what only the outside can see. If this ends, the server notices and stops."""
    def work():
        while True:
            try:
                pipe = listener.accept()
            except Exception:  # noqa: BLE001 - closed, or broken: the server gets no answer and ends (exit code 77)
                return
            with pipe, contextlib.suppress(OSError, RuntimeError):
                pipe.settimeout(5)
                pipe.sendall(json.dumps(connections(child)).encode() + b"\n")
                pipe.recv(1)  # until the other side has read it: closing a pipe drops what is still in it

    threading.Thread(target=work, daemon=True).start()


def loopback_listener(port):
    sock = socket.socket()
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # nobody else may take the same port as well
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen(128)
        return sock
    except BaseException:
        sock.close()
        raise


def run_server(python=None):
    """Check everything, start the server in its container and relay until it ends. Returns its exit code."""
    mode, port = os.environ.get("STUDIO_MODE", ""), int(os.environ["STUDIO_PORT"])
    if mode not in ("offline", "enterprise") or not 0 < port < 65536:
        raise ValueError(f"STUDIO_MODE={mode} STUDIO_PORT={port}")
    verified_policy(mode)
    home = Path(os.environ["STUDIO_HOME"])
    if not home.is_absolute():
        raise ValueError(f"STUDIO_HOME={home}")
    if mode == "enterprise":
        ready(home)
    home.mkdir(parents=True, exist_ok=True)
    temp = Path(os.environ.get("TEMP") or home)
    if temp == home or not temp.is_relative_to(home) or not temp.is_dir() or is_link(temp):
        temp = home / "tmp"
        temp.mkdir(exist_ok=True)

    sid = container(mode)
    for folder in programs():
        allow(folder, sid, READ)
    if mode == "enterprise":
        allow(home, sid, MODIFY, whole_drive=True)
        allow(temp, sid, MODIFY)  # made by the supervisor with a list of its own, see `allow`
    else:
        for folder, mask in data_folders(home).items():
            allow(folder, sid, mask)

    env = {k: v for k, v in os.environ.items() if k not in CHECKED}
    if (BASE / "server/static").is_dir():  # the packaged Studio, as in start.ps1
        env.update(STUDIO_STATIC_DIR=str(BASE / "server/static"), STUDIO_PORTABLE="1", PYTHONDONTWRITEBYTECODE="1")
    with contextlib.ExitStack() as cleanup:
        window = cleanup.enter_context(loopback_listener(port))
        # Nobody answers here. The server must not get through to it, see `guard_windows.outside_closed`.
        probe = cleanup.enter_context(loopback_listener(0))
        with socket.create_connection(probe.getsockname(), timeout=5):
            pass
        listener, questions = Listener(sid), Listener(sid)
        cleanup.callback(listener.close)
        cleanup.callback(questions.close)
        env.update(STUDIO_POLICY_CHECKED="1", STUDIO_LOOK=questions.address, STUDIO_OUTSIDE_PORT=str(probe.getsockname()[1]),
                   STUDIO_INSIDE=json.dumps({"pipe": listener.address, "temp": str(temp)}))
        if mode == "enterprise":
            env["STUDIO_VAULT_CHECKED"] = str(home)
        empty = os.open(os.devnull, os.O_RDONLY)
        cleanup.callback(os.close, empty)
        outputs = []
        for stream in (sys.stdout, sys.stderr):
            try:
                outputs.append(stream.fileno())
            except (AttributeError, OSError, ValueError):  # started without a console and without a pipe
                outputs.append(os.open(os.devnull, os.O_WRONLY))
                cleanup.callback(os.close, outputs[-1])
        command = [python or sys.executable, "-IB", str(BASE / "modes_windows.py"), "inside"]
        child = host().start(command, env, BASE, sid, [], empty, *outputs)
        cleanup.callback(child.close)
        answer(questions, child)
        relay = Outside(window, listener)
        while (code := child.wait(0.5)) is None:
            if relay.failed:
                print(f"The connection to the server broke: {relay.failed}", file=sys.stderr, flush=True)
                return 1
        relay.active.drain()
        return signed(code)


def serve():
    """Exit code of the server, or `REFUSED` if it was not started. A failed check never leads to a server without its lock."""
    for name in CHECKED:
        os.environ.pop(name, None)
    try:
        return run_server()
    except Exception as exc:  # noqa: BLE001 - whatever failed, the server must not run
        text = f"{exc.key}: {exc.detail}" if hasattr(exc, "key") else f"{type(exc).__name__}: {exc}"
        print(f"Studio did not start in its locked mode. {text}", file=sys.stderr, flush=True)
        return REFUSED


# ---- `inside`, in the container --------------------------------------------------------
class LocalPipes:
    """`_winapi` for asyncio. In a container a named pipe must be called \\\\.\\pipe\\LOCAL\\..., and asyncio uses such
    pipes for the output of every program it starts."""

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        return getattr(self._real, name)

    @staticmethod
    def _local(name):
        prefix = "\\\\.\\pipe\\"
        own = name.startswith(prefix) and not name.upper().startswith("\\\\.\\PIPE\\LOCAL\\")
        return prefix + "LOCAL\\" + name[len(prefix):] if own else name

    def CreateNamedPipe(self, name, *rest):
        return self._real.CreateNamedPipe(self._local(name), *rest)

    def CreateFile(self, name, *rest):
        return self._real.CreateFile(self._local(name), *rest)


def use_folder(temp):
    """Windows points these variables to the profile of the container, outside of the workspace. Take them back."""
    import tempfile

    os.environ.update(TEMP=temp, TMP=temp, TMPDIR=temp, LOCALAPPDATA=temp, APPDATA=temp)
    tempfile.tempdir = None
    if Path(tempfile.gettempdir()) != Path(temp):
        raise RuntimeError(f"Cannot write to {temp}")


def inside():
    """Prove the lock, then become the server."""
    try:
        settings = json.loads(os.environ.pop("STUDIO_INSIDE"))
        use_folder(settings["temp"])
        guard.check_sandbox()
        guard.open_new_folders()
        guard.null_device()
        import asyncio.windows_utils as pipes
        import msvcrt

        # Error reports of Windows hold pieces of the memory. All engines inherit this from the server.
        msvcrt.SetErrorMode(msvcrt.SEM_FAILCRITICALERRORS | msvcrt.SEM_NOGPFAULTERRORBOX)
        pipes._winapi = LocalPipes(pipes._winapi)
        import studio_server
        from studio_server import peer
    except Exception as exc:  # noqa: BLE001 - whatever failed, the server must not run
        print(f"Studio did not start in its locked mode. {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return REFUSED

    ports = []

    def elsewhere(address, port):
        found = loopback_listener(0)
        ports.append(found.getsockname()[1])
        return [found]

    # The port of the window belongs to `serve`. The server goes on using its number in the Host and Origin checks.
    studio_server.loopback_sockets, studio_server.port_answers = elsewhere, lambda *_, **__: False
    peer.checked_outside = True  # it only sees this relay, and `Outside._own` has looked at the other end
    relay = Inside(settings["pipe"], lambda: ports[0] if ports else 0)
    try:
        return studio_server.main()
    finally:
        relay.active.drain()


if __name__ == "__main__":
    if sys.argv[1:] == ["serve"]:
        sys.exit(serve())
    if sys.argv[1:] == ["inside"]:
        sys.exit(inside())
    if len(sys.argv) == 4 and sys.argv[1] == "guard":
        os.write(1, b"r")  # `guardian` waits for it
        os.close(1)
        sys.exit(guard_volume(Path(sys.argv[2]), Path(sys.argv[3]), sys.stdin.buffer))
    sys.exit("modes_windows.py serve")
