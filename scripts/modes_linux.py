"""Linux backend of the security modes: the network lock, the encrypted workspace and what the supervisor asks the system.

The lock is a user, network and mount namespace around the whole app. It starts only if every step worked.

What it does not cover (docs/MODES.md):
- Sockets with a path cross network namespaces. The window needs the session bus, so a program that knows how can ask
  the systemd of the same user, or another program of the desktop, to do something outside the lock. The variables that
  point there do not reach the server and the models, and the sockets of the name resolution and of container services
  are hidden. Abstract sockets belong to the network namespace and are out of reach.
- /proc is shared. A program in the lock sees the other processes of this user and may send them signals, but it cannot
  read or change them: that needs a capability in the outer user namespace (cap_ptrace_access_check, commoncap.c).
- While the workspace is open, every program of the same user can read it.
"""

import contextlib
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import resource
import secrets
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time

from studio_server import guard_linux as guard

BASE = Path(__file__).resolve().parent
BACKUP_SUFFIX = ".gocryptfs"
own_password = False  # the supervisor asks for the passphrase and hands it over
LOCK_FAILED = 78  # exit code of `enter` if it did not start the app; 75 to 77 belong to the server
# Folders that only an administrator can write to. The last two are NixOS.
PATH = "/usr/local/bin:/usr/bin:/bin:/usr/local/sbin:/usr/sbin:/sbin:/run/wrappers/bin:/run/current-system/sw/bin"


class Problem(Exception):
    """A failure with a text of its own in the app. `detail` is shown as it is."""

    def __init__(self, key, detail=""):
        super().__init__(key)
        self.key, self.detail = key, str(detail)


# ---- places ----------------------------------------------------------------------------
def root():
    """Always the same folder. XDG_DATA_HOME or HOME may differ between a terminal and the menu of the desktop, and an
    empty second folder would mean: no saved mode, so Standard without a question."""
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/share/cloudfree-studio-enterprise"


def vault():
    return root() / guard.WORKSPACE


def policy_path():
    return Path("/etc/cloudfree-studio/policy.json")


def cipher(folder):
    """The folder of gocryptfs inside a workspace or a backup. Next to it lies `NOTE`."""
    return Path(folder).resolve() / guard.CIPHER


def mount_point(folder):
    return Path(folder).resolve().parent / "mount"


# ---- the lock --------------------------------------------------------------------------
NEWNS, NEWUSER, NEWNET = 0x00020000, 0x10000000, 0x40000000  # CLONE_*, include/uapi/linux/sched.h
SIOCSIFFLAGS = 0x8914  # include/uapi/linux/sockios.h
PR_SET_DUMPABLE, PR_CAPBSET_DROP, PR_SET_NO_NEW_PRIVS, PR_GET_NO_NEW_PRIVS = 4, 24, 38, 39  # linux/prctl.h
PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL = 47, 4
CAPABILITY_VERSION_3 = 0x20080522  # linux/capability.h
MS_RDONLY, MS_NOSUID, MS_NODEV, MS_NOEXEC, MS_REMOUNT, MS_BIND, MS_REC = 1, 2, 4, 8, 32, 4096, 16384  # linux/mount.h
# Services outside the lock that answer on a socket with a path. glibc asks the first three for names (nss-resolve,
# nscd, nss-mdns), so a name would leave the computer although the network is gone. The system bus offers the same
# service (org.freedesktop.resolve1). The systemd of the person starts any program, the others start containers and
# virtual machines or install packages.
HIDDEN = ("/run/systemd/resolve", "/run/nscd", "/run/avahi-daemon", "/run/dbus", "/run/user/{uid}/systemd",
          "/run/docker.sock", "/run/podman", "/run/containerd", "/run/user/{uid}/podman", "/run/user/{uid}/docker.sock",
          "/run/libvirt", "/run/user/{uid}/libvirt", "/run/snapd.socket", "/run/cups",
          "/var/lib/lxd/unix.socket", "/var/snap/lxd/common/lxd/unix.socket", "/var/lib/incus/unix.socket",
          "{home}/.docker/desktop/docker.sock", "{home}/.docker/run/docker.sock", "{home}/.rd/docker.sock")
# What the desktop session or a shell of this person starts later, without the lock. In the lock it is read-only.
# The first two are made if they are missing: a locked program could make them itself. A missing file has no such lid.
START_FOLDERS = ("{config}/autostart", "{config}/systemd/user")
START_FILES = ("{config}/environment.d", "{config}/plasma-workspace", "{home}/.local/share/systemd", "{home}/.local/bin",
               "{home}/.local/share/applications", "{home}/.local/share/dbus-1", "{home}/.ssh", "{home}/.profile",
               "{home}/.bashrc", "{home}/.bash_profile", "{home}/.bash_login", "{home}/.zshenv", "{home}/.zprofile",
               "{home}/.zshrc", "{home}/.xprofile", "{home}/.xsessionrc")
# Not needed by the app, and each one leads to a program outside the lock or loads foreign code.
UNWANTED = ("SSH_AUTH_SOCK", "SSH_AGENT_PID", "GPG_AGENT_INFO", "DOCKER_HOST", "CONTAINER_HOST", "NOTIFY_SOCKET",
            "LISTEN_FDS", "LISTEN_PID", "LD_PRELOAD", "LD_AUDIT", "BASH_ENV", "ENV")


def libc():
    return ctypes.CDLL(None, use_errno=True)


def checked(result, what):
    if result < 0:
        code = ctypes.get_errno()
        raise OSError(code, f"{what}: {os.strerror(code)}")
    return result


def prctl(option, *values):
    numbers = [ctypes.c_ulong(v) for v in (*values, 0, 0, 0, 0)[:4]]
    return checked(libc().prctl(ctypes.c_int(option), *numbers), f"prctl {option}")


def mount(source, target, kind, flags, data):
    texts = [None if t is None else os.fsencode(t) for t in (source, target, kind)]
    checked(libc().mount(*texts, ctypes.c_ulong(flags), None if data is None else data.encode()), f"mount {target}")


def write_once(path, text):
    """The kernel accepts a map only in a single write (user_namespaces(7))."""
    fd = os.open(path, os.O_WRONLY)
    try:
        os.write(fd, text.encode())
    finally:
        os.close(fd)


def place_of(name):
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    return Path(name.format(uid=os.getuid(), home=home, config=os.environ.get("XDG_CONFIG_HOME") or home / ".config"))


def hide_services():
    for name in HIDDEN:
        place = place_of(name)
        if not os.path.exists(place):  # also False if this user cannot get there, and then nothing in the lock can
            continue
        if place.is_dir():
            flags = MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC
            mount("tmpfs", place.resolve(), "tmpfs", flags, "size=4k,mode=0555")
        else:
            mount("/dev/null", place.resolve(), None, MS_BIND, None)


def protect_files():
    """Read-only in the lock: the folder of the supervisor (mode, engine list), the start files and the AppImage.

    A folder mounted inside keeps its own rights, so the open workspace in `root()` stays writable.
    """
    root().mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in START_FOLDERS:
        with contextlib.suppress(OSError):  # who cannot make it here cannot make it in the lock either
            place_of(name).mkdir(mode=0o700, parents=True, exist_ok=True)
    image = os.environ.get("APPIMAGE")
    for place in (root(), *map(place_of, START_FOLDERS + START_FILES), *([Path(image)] if image else [])):
        if not os.path.exists(place):
            continue
        place = place.resolve()
        mount(place, place, None, MS_BIND | MS_REC, None)
        kept = os.statvfs(place).f_flag & (MS_NOSUID | MS_NODEV | MS_NOEXEC)  # the kernel refuses to drop these
        mount(None, place, None, MS_REMOUNT | MS_BIND | MS_RDONLY | kept, None)


def loopback_up():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
        fcntl.ioctl(control, SIOCSIFFLAGS, struct.pack("16sh22x", b"lo", guard.IFF_UP))


def drop_rights():
    """Give up every capability for good, for this process and all that it starts."""
    last = int((guard.PROC / "sys/kernel/cap_last_cap").read_text())
    for number in range(last + 1):
        prctl(PR_CAPBSET_DROP, number)
    prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL)
    header = struct.pack("Ii", CAPABILITY_VERSION_3, 0)
    checked(libc().capset(header, bytes(24)), "capset")  # effective, permitted, inheritable: two words each
    prctl(PR_SET_NO_NEW_PRIVS, 1)


def isolate():
    """Move this process into the lock. Raises OSError or RuntimeError if any step does not work.

    Ubuntu 24.04 and later either refuse the namespace or allow it without capabilities (AppArmor profile
    `unprivileged_userns`). In the second case the first line of the map is refused with EPERM (map_write in
    kernel/user_namespace.c), so both end here.
    """
    user, group = os.getuid(), os.getgid()
    if os.geteuid() != user or os.getegid() != group:
        raise RuntimeError("Do not start Studio with changed rights")
    outside = os.readlink(guard.PROC / "self/ns/net")
    os.unshare(NEWUSER | NEWNET | NEWNS)
    write_once(guard.PROC / "self/setgroups", "deny")
    write_once(guard.PROC / "self/uid_map", f"{user} {user} 1\n")
    write_once(guard.PROC / "self/gid_map", f"{group} {group} 1\n")
    hide_services()
    protect_files()
    loopback_up()
    drop_rights()
    if os.readlink(guard.PROC / "self/ns/net") == outside or not guard.own_namespace() or not guard.own_network():
        raise RuntimeError("The network is still shared")
    if guard.interfaces_up() != ["lo"]:
        raise RuntimeError("Unexpected network interface")
    if not guard.powerless():
        raise RuntimeError("Capabilities are left")


def enter(command):
    """Replace this process with `command` inside the lock. Never returns: any failure ends without starting it."""
    try:
        isolate()
        # 1 instead of 0: with 0 the kernel would still hand the memory to a crash reporter (coredump_pipe, fs/coredump.c)
        size = 1 if resource.getrlimit(resource.RLIMIT_CORE)[1] else 0  # a lower limit cannot be raised
        resource.setrlimit(resource.RLIMIT_CORE, (size, size))
        env = {k: v for k, v in os.environ.items() if k not in UNWANTED}
        bundle = env.get("APPDIR")
        if bundle and Path(command[0]).is_relative_to(bundle):
            os.chdir(Path(bundle) / "usr")  # inside an AppImage WebKit looks for its programs from here
        os.closerange(3, os.sysconf("SC_OPEN_MAX"))  # an open socket would still belong to the outer network
        os.execve(command[0], command, env)
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, the app must not start
        print(f"Network lock not possible: {exc}", file=sys.stderr)
    finally:
        sys.stderr.flush()
        os._exit(LOCK_FAILED)


def command(app, mode):
    if mode == "standard":
        return [str(app)]
    return [sys.executable, "-IB", str(Path(__file__).resolve()), "enter", str(app)]


def popen_options():
    return {"start_new_session": True}


def session_id(process):
    return process.pid  # `enter` replaces itself with the app, so the number stays the same


def tool(*names):
    """A program of the system. Never one from a folder of the person."""
    return next((found for name in names if (found := shutil.which(name, path=PATH))), None)


def prepare(mode):
    if mode == "standard":
        return
    helper = tool("nvidia-modprobe")
    if helper:  # setuid, so it does nothing inside the lock; CUDA needs the device files that it makes
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run([helper, "-u", "-c", "0"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
    probe = command(sys.executable, mode) + ["-IS", "-c", "pass"]
    try:
        done = subprocess.run(probe, stdin=subprocess.DEVNULL, capture_output=True, timeout=30, cwd="/")
    except (OSError, subprocess.SubprocessError) as exc:
        raise Problem("namespace", exc) from exc
    if done.returncode:
        lines = done.stderr.decode(errors="replace").strip().splitlines()
        raise Problem("namespace", lines[-1] if lines else done.returncode)
    if mode == "enterprise":
        if not tool("gocryptfs"):
            raise Problem("gocryptfs")
        if not tool("fusermount3", "fusermount"):
            raise Problem("gocryptfs", "fusermount3")
        if not os.access("/dev/fuse", os.R_OK | os.W_OK):
            raise Problem("gocryptfs", "/dev/fuse")
        # From here on this process and gocryptfs hold the passphrase or the key. `enter` explains the 1.
        hard = resource.getrlimit(resource.RLIMIT_CORE)[1]
        resource.setrlimit(resource.RLIMIT_CORE, (1 if hard else 0, hard))


# ---- environment -----------------------------------------------------------------------
# The supervisor starts the window with a clean environment. A window on Linux needs these from the desktop session.
SESSION = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS", "XDG_RUNTIME_DIR",
           "XDG_SESSION_TYPE", "XDG_SESSION_ID", "XDG_SESSION_DESKTOP", "XDG_CURRENT_DESKTOP", "DESKTOP_SESSION",
           "XDG_DATA_DIRS", "XDG_CONFIG_DIRS", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
           "LANGUAGE", "XMODIFIERS", "DRI_PRIME", "CUDA_VISIBLE_DEVICES",
           "APPDIR", "APPIMAGE", "LD_LIBRARY_PATH")  # the last three: set by the AppImage for its own libraries
FAMILIES = ("LC_", "GTK_", "GDK_", "GIO_EXTRA_", "GSETTINGS_", "WEBKIT_", "XCURSOR_", "VK_", "GGML_", "MESA_", "LIBGL_",
            "__GLX_", "__NV_", "__EGL_")
ONLINE = ("http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR")


def environment(mode, home, tmp):
    names = [k for k in os.environ if k in SESSION or k.startswith(FAMILIES) or mode == "standard" and k in ONLINE]
    env = {k: os.environ[k] for k in names}
    env["PATH"] = PATH
    if mode == "enterprise":
        # Caches, recently used files and the Trash name what is in the workspace, so they stay in it
        own, tmp = Path(home) / ".xdg", Path(tmp)
        env.update(
            XDG_DATA_HOME=str(own / "data"),
            XDG_STATE_HOME=str(own / "state"),
            XDG_CACHE_HOME=str(tmp / "cache"),
            __GL_SHADER_DISK_CACHE_PATH=str(tmp / "cache"),
        )
    return env


# ---- files of the administrator, folders of the person ---------------------------------
def trusted(path):
    """False without a file. True if only the administrator can change it and the way to it. Else PermissionError.

    The server asks again from inside the lock. There, every user but this one has the overflow number, root too. So
    inside our own namespace that number is enough if this user cannot write to the item. The supervisor has done the
    strict check outside, and the server compares the content with what the supervisor handed over.
    """
    path = Path(path)
    inside = guard.own_namespace()
    unmapped = int((guard.PROC / "sys/kernel/overflowuid").read_text()) if inside else None
    for item in [*reversed(path.parents), path]:
        try:
            info = item.lstat()
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(info.st_mode) or info.st_mode & 0o022:
            raise PermissionError(item)
        if info.st_uid != 0 and not (inside and info.st_uid == unmapped and not os.access(item, os.W_OK)):
            raise PermissionError(item)
    return True


def secure_folder(path):
    path = Path(path)
    if not path.is_symlink():
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError(path)
    return path


@contextlib.contextmanager
def lock(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def to_trash(path):
    from studio_server import platform_support

    path = Path(path)
    if path.is_symlink():
        raise PermissionError(path)
    return platform_support.move_to_trash(path)


# ---- the encrypted workspace -----------------------------------------------------------
# Exit codes of gocryptfs (internal/exitcodes/exitcodes.go)
LOAD_CONF, WRONG_PASSWORD = 8, 12
NOTE = "workspace.json"  # first day of the content and the checksum of gocryptfs.conf; no secret
MAX_PASSWORD = 2048  # bytes, internal/readpassword/read.go
EARLIEST = 1_577_836_800  # 2020-01-01: an older date is a broken clock or file system, never a reason to expire


def failure(code, text):
    return subprocess.CalledProcessError(code, "gocryptfs", stderr=text.encode())


def gocryptfs(*arguments, password):
    """Run gocryptfs. The passphrase goes through standard input: one line (internal/readpassword/read.go).

    Messages go to memory, not to a pipe: with -nosyslog the part that stays keeps the stream open, so a pipe would
    never end, and it would end the mount if we closed it.
    """
    if not 0 < len(password) <= MAX_PASSWORD or b"\n" in password:
        raise failure(WRONG_PASSWORD, "The passphrase cannot be used")
    program = tool("gocryptfs")
    if not program:
        raise Problem("gocryptfs")
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "XDG_RUNTIME_DIR") if k in os.environ}
    memory = os.fdopen(os.memfd_create("gocryptfs"), "w+b") if hasattr(os, "memfd_create") else tempfile.TemporaryFile()
    with memory as messages:
        done = subprocess.run([program, "-q", "-nosyslog", *map(str, arguments)], input=password + b"\n",
                              stdout=subprocess.DEVNULL, stderr=messages, env={**env, "PATH": PATH}, cwd="/",
                              start_new_session=True)
        messages.seek(0)
        text = messages.read(4096).decode(errors="replace").strip()
    if done.returncode:
        raise failure(done.returncode, text or f"gocryptfs {done.returncode}")


def configuration(folder):
    """(checksum, problem) of gocryptfs.conf."""
    path = cipher(folder) / "gocryptfs.conf"
    try:
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("link")
        raw = path.read_bytes()
        data = json.loads(raw)
        if not data["EncryptedKey"] or not data["ScryptObject"] or "PlaintextNames" in data["FeatureFlags"]:
            raise ValueError("content")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return "", f"gocryptfs.conf: {type(exc).__name__}: {exc}"
    return hashlib.sha256(raw).hexdigest(), ""


def note(folder):
    try:
        data = json.loads((Path(folder) / NOTE).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_note(folder, **data):
    path = Path(folder) / NOTE
    work = path.with_name(f".{NOTE}.{secrets.token_hex(8)}")
    work.write_text(json.dumps(data))
    work.replace(path)


def valid(folder):
    """Looks like a workspace: something `attach` can open with the right passphrase."""
    folder = Path(folder)
    return not folder.is_symlink() and folder.is_dir() and not configuration(folder)[1]


def create(folder, password):
    """All or nothing: the workspace appears under its name only when it is complete."""
    folder = Path(folder)
    work = folder.with_name(".new-" + secrets.token_hex(8))
    work.mkdir(mode=0o700)
    try:
        cipher(work).mkdir(mode=0o700)
        gocryptfs("-init", cipher(work), password=password)
        tag, problem = configuration(work)
        if problem:
            raise failure(LOAD_CONF, problem)
        write_note(work, created=time.time(), config=tag)
        os.sync()
        work.rename(folder)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)  # only the unfinished folder made above, nothing was in it yet
        raise


def attach(folder, password):
    """Mount the workspace, create it first if it does not exist. Returns the folder with the readable files."""
    folder = Path(folder)
    if folder.is_symlink():
        raise PermissionError(folder)
    point = mount_point(folder)
    if any(m.point == str(point) for m in guard.mounts()):
        raise Problem("folder", point)  # `mounted` and `detach` come first; anything else there is not ours
    secure_folder(point)
    if any(point.iterdir()):
        raise Problem("folder", point)
    if not folder.exists():
        create(folder, password)
    secure_folder(folder)
    tag, problem = configuration(folder)
    if problem:
        raise failure(LOAD_CONF, problem)
    known = note(folder)
    try:
        gocryptfs("-nodev", "-nosuid", cipher(folder), point, password=password)
        if not guard.workspace_mount(point, cipher(folder)):
            raise Problem("folder", point)
        point.chmod(0o700)
        secure_folder(point)
        if known.get("config") != tag:  # a new passphrase set with gocryptfs itself, or a lost note
            write_note(folder, created=created(folder), config=tag)
        return point
    except subprocess.CalledProcessError as exc:
        # A changed key in the file looks like a wrong passphrase to gocryptfs. The checksum tells them apart.
        if exc.returncode == WRONG_PASSWORD and known.get("config", tag) != tag:
            raise failure(LOAD_CONF, "gocryptfs.conf was changed or is damaged") from exc
        raise
    except BaseException:  # also a signal: the part of gocryptfs that mounts is a process of its own and would go on
        detach(folder, force=True)
        raise


@contextlib.contextmanager
def guardian(folder, lock_file):
    """Close the workspace even if this process is killed: gocryptfs has a session of its own and would go on.

    The guardian waits outside the lock and outside our session for the end of a pipe. Gives a function that sends it
    away, for the time when the workspace is closed. Without that word it closes the workspace itself.
    """
    command = [sys.executable, "-IB", str(Path(__file__).resolve()), "guard", str(folder), str(lock_file)]
    try:
        # close_fds: an AppImage stays mounted as long as somebody holds the pipe of its runtime. The guardian runs
        # from there and must outlive us. Python's own files are not inherited in any case.
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   cwd="/", start_new_session=True, close_fds=False)
    except OSError as exc:
        raise Problem("volume", exc) from exc
    try:
        with process.stdout as answer:
            if answer.read(1) != b"r":  # it did not start properly
                raise Problem("volume", "guard")

        def closed():
            with contextlib.suppress(OSError):  # it was ended from outside
                process.stdin.write(b"done")
                process.stdin.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(5)

        yield closed
    finally:
        with contextlib.suppress(OSError):
            process.stdin.close()


def guard_workspace(folder, lock_file, stream, patience=20, busy=5):
    """The guardian itself. The window ends by itself when its supervisor is gone, so it gets the time for that."""
    if stream.read():
        return
    end = time.monotonic() + busy
    while True:
        try:
            with lock(lock_file):
                return close_after(folder, patience)
        except BlockingIOError:  # Linux frees the lock of a killed process a moment after its pipes
            if time.monotonic() >= end:
                return  # a new supervisor runs, and closes what it finds
            time.sleep(0.1)


def close_after(folder, patience):
    place = mounted(folder)
    end = time.monotonic() + patience
    while place and time.monotonic() < end and any(uses(p.pid, str(place[1])) for p in own_processes()):
        time.sleep(0.5)
    if place:
        stop_leftovers(None, place[1])
    detach(folder, force=True)


def wrong_passphrase(exc):
    return exc.returncode == WRONG_PASSWORD


def mounted(folder):
    """(encrypted folder, mount point) or None. Also finds a mount whose program has died."""
    source = str(cipher(folder)).replace(",", "_")
    for item in guard.mounts():
        if item.kind == "fuse.gocryptfs" and item.source == source:
            return item.source, Path(item.point)
    return None


def own_processes():
    """Running processes of this user, without this one."""
    for process in guard.processes():
        try:
            if process.pid != os.getpid() and process.state != "Z" and guard.status(process.pid)["Uid"].split()[0] == str(os.getuid()):
                yield process
        except (OSError, KeyError):
            continue


def keepers(folder):
    """The gocryptfs processes that hold the key of this workspace."""
    wanted = os.fsencode(cipher(folder))
    found = []
    for process in own_processes():
        try:
            words = (guard.PROC / str(process.pid) / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if os.path.basename(words[0]) == b"gocryptfs" and wanted in words:
            found.append(process.pid)
    return found


def closed(folder, seconds):
    end = time.monotonic() + seconds
    while mounted(folder) or keepers(folder):
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
    return True


def detach(folder, force=False):
    """Close the workspace. True only if it is no longer mounted and the program with the key has ended.

    With `force` the folder disappears at once, also under programs that still use it, and gocryptfs is ended. Files
    they still have open cannot be read any more then, except for parts the kernel already holds in its cache.
    """
    program = tool("fusermount3", "fusermount")

    def unmount(*lazy):
        found = mounted(folder)
        if found and program:
            subprocess.run([program, "-u", *lazy, str(found[1])], capture_output=True, cwd="/")

    unmount()
    if closed(folder, 0 if mounted(folder) else 5):
        return True
    if force:
        unmount("-z")
        for sig in (signal.SIGTERM, signal.SIGKILL):
            send(keepers(folder), sig)
            if closed(folder, 2):
                return True
            unmount("-z")  # without its program the mount is dead and cannot be busy any more
    return closed(folder, 0)


def created(folder):
    """First day of the content. A copy keeps it: it is in `NOTE`, and gocryptfs.conf is written only once."""
    folder = Path(folder)
    dates = [note(folder).get("created")]
    with contextlib.suppress(OSError):
        dates.append((cipher(folder) / "gocryptfs.conf").stat().st_mtime)
    dates = [d for d in dates if type(d) in (int, float) and d >= EARLIEST]
    if not dates:
        raise FileNotFoundError(folder)
    return float(min(dates))


def contents(folder):
    """Sorted entries of a closed workspace. Sockets of a session that crashed are nothing to keep."""
    for item in sorted(Path(folder).rglob("*")):
        kind = item.lstat().st_mode
        if stat.S_ISREG(kind) or stat.S_ISDIR(kind) or stat.S_ISLNK(kind):
            yield item


def copy(source, target):
    """A complete copy with all dates. The caller compares both with `fingerprint`."""
    source, target = Path(source), Path(target)
    if source.is_symlink():
        raise PermissionError(source)

    def special(folder, names):
        kinds = {n: os.lstat(os.path.join(folder, n)).st_mode for n in names}
        return [n for n, k in kinds.items() if not (stat.S_ISREG(k) or stat.S_ISDIR(k) or stat.S_ISLNK(k))]

    shutil.copytree(source, target, symlinks=True, ignore=special)


def fingerprint(folder):
    """Like `fingerprint` in studio_modes.py, but a link is content here: gocryptfs stores it as an encrypted link."""
    digest = hashlib.sha256()
    for item in contents(folder):
        name = os.fsencode(item.relative_to(folder)) + b"\0"
        if item.is_symlink():
            digest.update(name + b"-> " + os.fsencode(os.readlink(item)) + b"\0")
        elif item.is_file():
            with item.open("rb") as stream:
                digest.update(name + hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


# ---- processes -------------------------------------------------------------------------
def send(pids, sig):
    for pid in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(pid, sig)


def below(path, roots):
    return any(path == r or path.startswith(r + "/") for r in roots)


def uses(pid, place):
    """The process has a file, its working folder, its program or a library below `place`."""
    folder = guard.PROC / str(pid)
    links = [folder / "cwd", folder / "root", folder / "exe"]
    with contextlib.suppress(OSError):
        links += list((folder / "fd").iterdir())
    for link in links:
        with contextlib.suppress(OSError):
            if below(os.readlink(link), [place]):
                return True
    with contextlib.suppress(OSError):
        maps = (folder / "maps").read_text(errors="surrogateescape")
        return any(below(line.split(None, 5)[5], [place]) for line in maps.splitlines() if len(line.split(None, 5)) == 6)
    return False


def leftovers(session, mount=None):
    """Own processes that outlived the window: of its session, or a program of Studio that keeps the workspace busy."""
    place = str(mount) if mount else None
    roots = [str(BASE), *([place] if place else [])]
    found = []
    for process in own_processes():
        same = bool(session) and process.session == session
        if not same and place:
            try:
                program = os.readlink(guard.PROC / str(process.pid) / "exe")
            except OSError:
                continue
            same = below(program, roots) and uses(process.pid, place)
        if same:
            found.append(process.pid)
    return found


def stop_leftovers(session, mount=None):
    for sig, seconds in ((signal.SIGINT, 8), (signal.SIGTERM, 4), (signal.SIGKILL, 2)):
        pids = leftovers(session, mount)
        send(pids, sig)
        end = time.monotonic() + seconds
        while pids and time.monotonic() < end:
            time.sleep(0.2)
            pids = leftovers(session, mount)
        if not pids:
            return


# ---- the person and the system ---------------------------------------------------------
def kill(process):
    """End a window that no longer reacts, with what it started in its group."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(3)


def message(text):
    """Last resort without the app's own dialogs: whatever this desktop has, and always the terminal."""
    print(text, file=sys.stderr)
    for name, *arguments in (("zenity", "--error", "--no-markup", "--text"), ("kdialog", "--error"), ("xmessage",)):
        program = tool(name)
        if program and subprocess.run([program, *arguments, text], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode in (0, 1):
            return


def authorize():
    """False if the person cancelled, may not approve, or this desktop has no window for it (pkexec(1): 126, 127)."""
    program = tool("pkexec")
    if not program:
        return False
    return subprocess.run([program, "/usr/bin/true"], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def loginctl(*arguments):
    program = tool("loginctl")
    if not program:
        return None
    try:
        done = subprocess.run([program, *arguments], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def locked():
    """True if the screen is locked or somebody else sits at it, None if the system does not say.

    LockedHint is set by the desktop. GNOME and KDE do; with a screen locker that does not, only the idle time helps.
    """
    # An app started from a menu often runs outside the session, so `self` would not find it
    def look(session):
        text = loginctl("show-session", session, "-p", "LockedHint", "-p", "Active") if session else None
        return dict(line.split("=", 1) for line in (text or "").splitlines() if "=" in line)

    # First the session with the screen. The variable can name another one, for example a terminal over SSH or tmux
    state = look((loginctl("show-user", str(os.getuid()), "-p", "Display", "--value") or "").strip())
    if not state.get("LockedHint"):
        state = look(os.environ.get("XDG_SESSION_ID"))
    if state.get("LockedHint") == "yes" or state.get("Active") == "no":
        return True
    return False if state.get("LockedHint") == "no" and state.get("Active") == "yes" else None


def idle_seconds():
    return None


# ---- approved downloads ----------------------------------------------------------------
class Listener:
    """A socket next to the workspace, in the folder only this user can open."""

    def __init__(self, path):
        self.path = path
        self.socket = socket.socket(socket.AF_UNIX)
        try:
            self.socket.bind(str(path))  # at most 107 bytes, unix(7)
            self.socket.listen(4)
            self.socket.settimeout(0.3)
        except BaseException:
            self.socket.close()
            raise

    def accept(self):
        return self.socket.accept()[0]

    def close(self):
        self.socket.close()
        self.path.unlink(missing_ok=True)

    def settimeout(self, seconds):
        self.socket.settimeout(seconds)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def listen(home):
    folder = secure_folder(Path(home).parent)
    for old in folder.glob(".broker-*"):
        old.unlink(missing_ok=True)  # from a run that ended without cleaning up
    path = folder / (".broker-" + secrets.token_hex(8))
    try:
        return str(path), Listener(path)
    except OSError as exc:
        raise Problem("folder", path) from exc


def run_worker(command, env, connection, stdin_bytes, stop):
    """One transfer. The worker writes straight into the connection. It ends with `stop`."""
    connection.setblocking(True)
    with subprocess.Popen(command, env=env, cwd="/", stdin=subprocess.PIPE, stdout=connection, stderr=subprocess.DEVNULL) as child:
        try:
            with contextlib.suppress(BrokenPipeError):  # the worker ended early; its exit code tells why
                child.stdin.write(stdin_bytes)
                child.stdin.close()
            while child.poll() is None and not stop.wait(0.25):
                pass
        finally:
            if child.poll() is None:
                child.kill()
        return child.wait()


# Landlock, include/uapi/linux/landlock.h. The three calls have the same number on every processor (scripts/syscall.tbl).
CREATE_RULESET, ADD_RULE, RESTRICT_SELF = 444, 445, 446
RULESET_VERSION, PATH_BENEATH, NET_PORT = 1, 1, 2
READ_FILE, READ_DIR, RESOLVE_UNIX = 1 << 2, 1 << 3, 1 << 16
BIND_TCP, CONNECT_TCP = 1, 2
CERTIFICATES = ("/etc/ssl", "/etc/pki", "/var/lib/ca-certificates", "/etc/ca-certificates", "/etc/crypto-policies", "/usr/share/ca-certificates", "/usr/share/pki")
CA_FILES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem", "/etc/ssl/ca-bundle.pem")
RESOLVER = ("/etc/resolv.conf", "/etc/hosts", "/etc/host.conf", "/etc/nsswitch.conf", "/etc/gai.conf", "/etc/services",
            "/run/systemd/resolve", "/run/NetworkManager", "/run/resolvconf", "/run/nscd", "/run/avahi-daemon")
LIBRARIES = ("/usr/lib", "/usr/lib64", "/lib", "/lib64", "/etc/ld.so.cache")


def ca_file():
    """The certificates of the system: Debian and Ubuntu, Fedora, Arch and Alpine, openSUSE."""
    return next((name for name in CA_FILES if os.path.isfile(name)), None)


def syscall(number, *values):
    return libc().syscall(ctypes.c_long(number), *values)


def file_rights(version):
    """Every file right this kernel can take away: 13 in version 1, then one more in 2, 3, 5 and 9."""
    return (1 << (13 + sum(version >= v for v in (2, 3, 5, 9)))) - 1


def landlock():
    """Read only certificates, resolver files and libraries, write nothing, reach only ports 443 and 53 over TCP.

    False if this kernel has no Landlock. Raises OSError if it has it and refuses.
    """
    version = syscall(CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(RULESET_VERSION))
    if version < 1:
        return False
    handled = file_rights(version)
    network = BIND_TCP | CONNECT_TCP if version >= 4 else 0
    scope = 3 if version >= 6 else 0  # abstract sockets and signals
    # A longer structure than the kernel knows is allowed as long as the rest is zero
    rules = checked(syscall(CREATE_RULESET, struct.pack("QQQ", handled, network, scope), ctypes.c_size_t(24), ctypes.c_uint32(0)),
                    "landlock_create_ruleset")
    try:
        for name in (*CERTIFICATES, *RESOLVER, *LIBRARIES, os.path.join(sys.base_prefix, "lib")):
            try:
                place = os.open(name, os.O_PATH | os.O_CLOEXEC)
            except FileNotFoundError:
                continue
            try:
                allowed = READ_FILE
                if stat.S_ISDIR(os.fstat(place).st_mode):
                    allowed |= READ_DIR | (RESOLVE_UNIX if name in RESOLVER else 0)
                rule = struct.pack("=Qi", allowed & handled, place)  # packed in the header
                checked(syscall(ADD_RULE, rules, PATH_BENEATH, rule, ctypes.c_uint32(0)), f"landlock_add_rule {name}")
            finally:
                os.close(place)
        for port in (443, 53) if network else ():
            rule = struct.pack("QQ", CONNECT_TCP, port)
            checked(syscall(ADD_RULE, rules, NET_PORT, rule, ctypes.c_uint32(0)), "landlock_add_rule")
        checked(syscall(RESTRICT_SELF, rules, ctypes.c_uint32(0)), "landlock_restrict_self")
    finally:
        os.close(rules)
    return True


def isolate_worker():
    """Called by model_worker.py before it reads its job. Raises if the minimum is out of reach.

    Minimum on every kernel: no new rights, no write to any file, no further process, no readable memory. Kernels from
    5.13 on usually add Landlock.
    """
    "localhost".encode("idna")
    with contextlib.suppress(OSError):
        socket.getaddrinfo("localhost", 443)  # loads the modules for name resolution while files are still readable
    for limit in (resource.RLIMIT_FSIZE, resource.RLIMIT_NPROC, resource.RLIMIT_CORE):
        resource.setrlimit(limit, (0, 0))
    prctl(PR_SET_DUMPABLE, 0)
    prctl(PR_SET_NO_NEW_PRIVS, 1)
    if prctl(PR_GET_NO_NEW_PRIVS) != 1:
        raise PermissionError("Unable to isolate worker")
    landlock()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "guard":
        for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, signal.SIG_IGN)  # the end of the login session is what it is here for
        os.write(1, b"r")  # `guardian` waits for it
        os.close(1)
        sys.exit(guard_workspace(Path(sys.argv[2]), Path(sys.argv[3]), sys.stdin.buffer))
    if len(sys.argv) < 3 or sys.argv[1] != "enter":
        sys.exit(f"{Path(__file__).name} enter <program>")
    enter(sys.argv[2:])
