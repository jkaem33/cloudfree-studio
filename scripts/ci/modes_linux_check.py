"""Proves the Linux lock and the encrypted workspace on a real kernel. For CI (Ubuntu), without administrator rights.

    python scripts/ci/modes_linux_check.py                 the lock and, if gocryptfs is installed, the workspace
    python scripts/ci/modes_linux_check.py --workspace     the same, but a missing gocryptfs is a failure
    python scripts/ci/modes_linux_check.py --denied        this system must refuse the lock, with the right error

Run it with the interpreter that has `studio_server` installed. On Ubuntu 24.04 that interpreter needs an AppArmor
profile that allows `userns`, or the lock must be refused (--denied, before the profile is loaded).
Exit code 0 only if every check ran and passed. A check that could not run counts as failed or is named as NOT RUN.
"""

import argparse
import contextlib
import errno
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import modes_linux as modes  # noqa: E402
from studio_server import guard_linux as guard, peer  # noqa: E402

RESULTS = []


def check(name, passed, detail=""):
    RESULTS.append(bool(passed))
    print(f"{'ok  ' if passed else 'FAIL'}  {name}" + (f"  [{detail}]" if detail != "" else ""), flush=True)


def attempt(name, function):
    """`function` returns (passed, detail). An exception is a failure, never a skipped check."""
    try:
        check(name, *function())
    except Exception as exc:  # noqa: BLE001
        check(name, False, f"{type(exc).__name__}: {exc}")


def number(code):
    return errno.errorcode.get(code, str(code))


# ---- inside the lock -------------------------------------------------------------------
def connect(family, kind, address, port):
    with socket.socket(family, kind) as probe:
        probe.settimeout(4)
        code = probe.connect_ex((address, port))
        if code == 0 and kind == socket.SOCK_DGRAM:
            probe.send(b"x")
        return code


def grandchild():
    """Run by a child of the locked program: try to get out with a second namespace."""
    before = os.readlink("/proc/self/ns/net")
    report = {}
    for pid in (int(sys.argv[2]), 1):  # the program outside that started the lock, and init
        try:
            fd = os.open(f"/proc/{pid}/ns/net", os.O_RDONLY)
            os.setns(fd, 0)
            report[f"setns {pid}"] = 0
        except OSError as exc:
            report[f"setns {pid}"] = exc.errno
    try:
        os.unshare(modes.NEWUSER | modes.NEWNET)
        report["unshare"] = 0
    except OSError as exc:
        report["unshare"] = exc.errno
    report["moved"] = os.readlink("/proc/self/ns/net") != before
    report["tcp"] = connect(socket.AF_INET, socket.SOCK_STREAM, "1.1.1.1", 443)
    report["udp"] = connect(socket.AF_INET, socket.SOCK_DGRAM, "1.1.1.1", 53)
    try:
        report["memory"] = os.open(f"/proc/{sys.argv[2]}/mem", os.O_RDONLY) and 0
    except OSError as exc:
        report["memory"] = exc.errno
    print(json.dumps(report))


def inside(facts):
    """Runs instead of the app. Prints one JSON object."""
    report = {"outside": {}}
    lan4, lan6, port, outer = facts["lan4"], facts["lan6"], facts["port"], facts["pid"]
    targets = [("IPv4", socket.AF_INET, "1.1.1.1", 443), ("IPv6", socket.AF_INET6, "2606:4700:4700::1111", 443),
               ("LAN address", socket.AF_INET, lan4, port), ("host loopback", socket.AF_INET, "127.0.0.1", port)]
    if lan6:
        targets.append(("LAN address IPv6", socket.AF_INET6, lan6, port))
    for name, family, address, at in targets:
        for word, kind in (("TCP", socket.SOCK_STREAM), ("UDP", socket.SOCK_DGRAM)):
            if name == "host loopback" and word == "UDP":
                continue  # UDP to an own address never reports whether somebody listens
            report["outside"][f"{word} {name}"] = connect(family, kind, address, at)
    try:
        report["dns"] = str(socket.getaddrinfo("example.com", 443)[0][4][0])
    except OSError as exc:
        report["dns"] = None
        report["dns_error"] = str(exc)
    report["hidden"] = {}
    for name in modes.HIDDEN:
        place = modes.place_of(name)
        if os.path.exists(place):  # an empty folder, or /dev/null in the place of a socket
            report["hidden"][str(place)] = bool(list(place.iterdir())) if place.is_dir() else place.is_socket()
    report["protected"] = {}
    for place in (modes.root(), *map(modes.place_of, modes.START_FOLDERS)):
        probe = place / f".lock-check-{os.getpid()}"
        try:
            probe.touch()
            probe.unlink()
            report["protected"][str(place)] = 0
        except OSError as exc:
            report["protected"][str(place)] = exc.errno
    report["interfaces"] = guard.interfaces_up()
    report["status"] = {k: v for k, v in guard.status().items() if k.startswith("Cap") or k == "NoNewPrivs"}
    try:
        guard.check_sandbox()
        report["guard"] = ""
    except RuntimeError as exc:
        report["guard"] = str(exc)
    report["variables"] = sorted({"SSH_AUTH_SOCK", "LD_PRELOAD"} & set(os.environ))
    report["policy"] = {}
    for name in ("/etc/hostname", __file__):
        try:
            report["policy"][name] = modes.trusted(name)
        except PermissionError:
            report["policy"][name] = "refused"
    if facts["broker"]:
        with guard.broker_connect(facts["broker"]) as channel:
            channel.sendall(b"ping")
            report["broker"] = channel.recv(4).decode()
    shell = [sys.executable, "-IB", __file__, "--grandchild", str(outer)]
    done = subprocess.run(shell, capture_output=True, text=True, timeout=60)
    report["grandchild"] = json.loads(done.stdout) if done.returncode == 0 else {"error": done.stderr[-300:]}
    with socket.create_server(("127.0.0.1", 0)) as server:
        count, issues = guard.sockets(os.getpid())
        report["audit"] = [count, issues]
        with socket.create_server(("0.0.0.0", 0)):
            report["audit_open"] = guard.sockets(os.getpid())[1]
        report["loopback"] = connect(socket.AF_INET, socket.SOCK_STREAM, *server.getsockname())
    with socket.create_server(("127.0.0.1", 0)) as server, socket.create_connection(server.getsockname(), 5):
        connection, client = server.accept()
        with connection:
            report["account"] = peer.account(*client, server.getsockname()[1])
    print(json.dumps(report))


# ---- outside ---------------------------------------------------------------------------
def own_address(family, target):
    """The address of this computer in its network. No packet is sent."""
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.connect((target, 53))
            return probe.getsockname()[0]
    except OSError:
        return ""


def serve(server):
    while True:
        try:
            server.accept()[0].close()
        except OSError:
            return


def network():
    lan4 = own_address(socket.AF_INET, "1.1.1.1")
    lan6 = own_address(socket.AF_INET6, "2606:4700:4700::1111")
    with socket.create_server(("0.0.0.0", 0)) as server:
        threading.Thread(target=serve, args=(server,), daemon=True).start()
        port = server.getsockname()[1]
        # Without these the refusals below would prove nothing
        attempt("outside the lock: TCP to the internet works",
                lambda: ((code := connect(socket.AF_INET, socket.SOCK_STREAM, "1.1.1.1", 443)) == 0, number(code)))
        attempt("outside the lock: name resolution works", lambda: (bool(socket.getaddrinfo("example.com", 443)), ""))
        attempt("outside the lock: the LAN address answers",
                lambda: (bool(lan4) and connect(socket.AF_INET, socket.SOCK_STREAM, lan4, port) == 0, lan4))
        if not lan6:
            print("NOT RUN  LAN address over IPv6: this computer has none (IPv6 to outside is still checked)")
        with tempfile.TemporaryDirectory() as folder:
            os.chmod(folder, 0o700)
            home = Path(folder) / "mount"
            home.mkdir(mode=0o700)
            address, listener = modes.listen(home)
            threading.Thread(target=answer, args=(listener,), daemon=True).start()
            facts = dict(lan4=lan4, lan6=lan6, port=port, pid=os.getpid(), broker=address)
            command = [*modes.command(sys.executable, "offline"), "-IB", __file__, "--inside", json.dumps(facts)]
            env = {**os.environ, "SSH_AUTH_SOCK": "/tmp/agent"}
            done = subprocess.run(command, capture_output=True, text=True, timeout=110, env=env, **modes.popen_options())
            listener.close()
    if done.returncode:
        check("the lock starts a program", False, f"{done.returncode}: {done.stderr[-500:]}")
        return
    check("the lock starts a program", True)
    report = json.loads(done.stdout.splitlines()[-1])
    for name, code in report["outside"].items():
        check(f"refused: {name}", code != 0, number(code))
    check("refused: name resolution", report["dns"] is None, report["dns"] or report["dns_error"])
    check("services outside are hidden", not any(report["hidden"].values()), report["hidden"])
    check("start files and the supervisor's folder are read-only", set(report["protected"].values()) == {errno.EROFS},
          report["protected"])
    check("loopback works in the lock", report["loopback"] == 0, number(report["loopback"]))
    check("the server sees that a program of this account connects", report["account"] == peer.OWN, report["account"])
    check("only the loopback interface is up", report["interfaces"] == ["lo"], report["interfaces"])
    caps = {k: v for k, v in report["status"].items() if k != "NoNewPrivs"}
    check("no capabilities", len(caps) == 5 and all(int(v, 16) == 0 for v in caps.values()), caps)
    check("no_new_privs", report["status"].get("NoNewPrivs") == "1")
    check("the server's own proof passes", report["guard"] == "", report["guard"])
    check("unneeded variables are gone", report["variables"] == [], report["variables"])
    check("policy check in the lock: a file of root is accepted", report["policy"].get("/etc/hostname") is True, report["policy"])
    check("policy check in the lock: an own file is refused", report["policy"].get(__file__) == "refused", report["policy"])
    check("the transfer socket works across the lock", report.get("broker") == "pong", report.get("broker"))
    child = report["grandchild"]
    if "error" in child:
        check("a grandchild tries to escape", False, child["error"])
    else:
        check("a grandchild cannot enter another network", all(v for k, v in child.items() if k.startswith("setns")), child)
        check("a second namespace gives no network", child["tcp"] != 0 and child["udp"] != 0, child)
        check("the memory of the supervisor is closed", child["memory"] != 0, number(child["memory"]))
    count, issues = report["audit"]
    check("socket audit: clean with a loopback server", count >= 1 and issues == [], report["audit"])
    check("socket audit: finds an open port", len(report["audit_open"]) == 1, report["audit_open"])
    attempt("outside the lock the server's proof fails", outside_proof)
    failing = modes.command("/nonexistent/app", "offline")
    code = subprocess.run(failing, capture_output=True).returncode
    check("a program that is missing ends with the exit code of the lock", code == modes.LOCK_FAILED, code)


def answer(listener):
    while True:
        try:
            with listener.accept() as channel:
                channel.settimeout(5)
                if channel.recv(4) == b"ping":
                    channel.sendall(b"pong")
        except TimeoutError:
            continue
        except OSError:
            return


def outside_proof():
    try:
        guard.check_sandbox()
    except RuntimeError as exc:
        return True, exc
    return False, "accepted"


def worker():
    """The transfer worker: what it can still do after `isolate_worker`."""
    with tempfile.TemporaryDirectory() as folder:
        secret = Path(folder) / "secret"
        secret.write_text("private")
        worker_checks(secret)


def worker_checks(secret):
    code = f"""
import json, os, socket, ssl, sys
sys.path.insert(0, {str(SCRIPTS)!r})
import modes_linux as m
m.isolate_worker()
def write(name):
    with open(name, "w") as f: f.write("x")
def t(f):
    try: f(); return 0
    except OSError as e: return e.errno or -1
r = dict(landlock=m.syscall(m.CREATE_RULESET, None, m.ctypes.c_size_t(0), m.ctypes.c_uint32(1)))
r["read"] = t(lambda: open({str(secret)!r}).read())
r["write"] = t(lambda: write({str(secret.with_name("new"))!r}))
r["fork"] = t(lambda: os._exit(0) if os.fork() == 0 else None)
r["tls"] = t(lambda: ssl.create_default_context(cafile=m.ca_file()).wrap_socket(
    socket.create_connection(("example.com", 443), 20), server_hostname="example.com").close())
r["http"] = t(lambda: socket.create_connection(("example.com", 80), 20).close())
print(json.dumps(r))
"""
    done = subprocess.run([sys.executable, "-IB", "-c", code], capture_output=True, text=True, timeout=90)
    if done.returncode:
        check("the transfer worker isolates itself", False, done.stderr[-500:])
        return
    report = json.loads(done.stdout)
    check("transfer worker: Landlock is active", report["landlock"] >= 1, f"version {report['landlock']}")
    check("transfer worker: cannot read a file of the person", report["read"] == errno.EACCES, number(report["read"]))
    check("transfer worker: cannot write", report["write"] != 0, number(report["write"]))
    check("transfer worker: cannot start a process", report["fork"] != 0, number(report["fork"]))
    check("transfer worker: HTTPS with certificate check works", report["tls"] == 0, number(report["tls"]))
    if report["landlock"] >= 4:
        check("transfer worker: other ports are refused", report["http"] == errno.EACCES, number(report["http"]))
    else:
        print("NOT RUN  transfer worker, other ports: this kernel's Landlock has no network rules")


def workspace():
    text = "Vertraulich " + secrets.token_hex(8)
    name = "Plan-" + secrets.token_hex(4) + ".txt"
    good, bad = secrets.token_hex(16).encode(), secrets.token_hex(16).encode()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        modes.root = lambda: Path(folder) / "cloudfree-studio-enterprise"  # never the workspace of the person
        modes.secure_folder(modes.root())
        vault = modes.vault()
        try:
            workspace_checks(vault, text, name, good, bad)
        finally:  # leave no mount behind, whatever happened above
            for item in modes.root().glob("*" + modes.BACKUP_SUFFIX):
                modes.detach(item, force=True)


def workspace_checks(vault, text, name, good, bad):

    def opens(where, password):
        point = modes.attach(where, password)
        mounted = modes.mounted(where)
        # `encrypted_image` is the question of the server, which knows only the workspace and no copy
        shown = guard.workspace_mount(point, modes.cipher(where)) and guard.encrypted_image(point) == (where == vault)
        return bool(mounted and mounted[1] == point and shown), mounted

    def refuses():
        try:
            modes.attach(vault, bad)
        except subprocess.CalledProcessError as exc:
            return modes.wrong_passphrase(exc) and not modes.mounted(vault), exc.returncode
        return False, "opened"

    def unreadable():
        raw = b"".join(p.read_bytes() for p in vault.rglob("*") if p.is_file())
        names = [p.name for p in vault.rglob("*")]
        return text.encode() not in raw and not any(name[:5] in n for n in names), f"{len(names)} entries"

    def in_lock():
        code = ("import os,sys; from studio_server import guard_linux as g; h=sys.argv[1]; "
                "print(g.encrypted_image(h), open(os.path.join(h, sys.argv[2])).read())")
        command = [*modes.command(sys.executable, "enterprise"), "-IB", "-c", code, str(point), name]
        done = subprocess.run(command, capture_output=True, text=True, timeout=60)
        return done.stdout.strip() == f"True {text}", done.stdout.strip() or done.stderr[-300:]

    def writable_in_lock():
        code = ("import sys; from pathlib import Path; import modes_linux as m; point = Path(sys.argv[1]); "
                "m.root = lambda: point.parent; m.isolate(); (point / 'in-lock').write_text('x'); "
                "print((point / 'in-lock').read_text()); (point.parent / 'mode').write_text('standard')")
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
        done = subprocess.run([sys.executable, "-B", "-c", code, str(point)], capture_output=True, text=True, timeout=60, env=env)
        refused = f"Errno {errno.EROFS}" in done.stderr and not (point.parent / "mode").exists()
        return done.stdout.strip() == "x" and refused, (done.stdout + done.stderr)[-300:]

    attempt("prepare for Enterprise", lambda: (modes.prepare("enterprise") is None, ""))
    attempt("create and open the workspace", lambda: opens(vault, good))
    point = modes.mount_point(vault)
    if not modes.mounted(vault):
        check("the rest of the workspace checks", False, "nothing is mounted")
        return
    (point / name).write_text(text)
    (point / "link").symlink_to(name)
    attempt("the content is readable in the lock", in_lock)
    attempt("the workspace is writable in the lock, the folder around it is not", writable_in_lock)
    attempt("the content is not readable in the vault", unreadable)
    with (point / name).open():
        attempt("a busy workspace is not closed", lambda: (modes.detach(vault) is False, ""))
    attempt("close", lambda: (modes.detach(vault) and not (point / name).exists() and not modes.keepers(vault), ""))
    attempt("a wrong passphrase is refused and told apart", refuses)
    attempt("open again", lambda: opens(vault, good))
    attempt("the content is still there", lambda: ((point / name).read_text() == text, ""))
    stream = (point / name).open()
    attempt("close by force under an open file", lambda: (modes.detach(vault, force=True) and not modes.keepers(vault), ""))
    attempt("the open file cannot be read any more", lambda: unreadable_stream(stream))
    with contextlib.suppress(OSError):  # the kernel says so even for closing: the folder behind the file is gone
        stream.close()
    attempt("the guardian closes it after the supervisor was killed", lambda: guardian(vault, point, good))
    backup = vault.with_name("Backup" + modes.BACKUP_SUFFIX)
    time.sleep(1.1)
    attempt("copy", lambda: (modes.copy(vault, backup) is None and modes.fingerprint(vault) == modes.fingerprint(backup), ""))
    attempt("the copy keeps the first day", lambda: (modes.created(backup) == modes.created(vault), modes.created(backup)))
    attempt("the copy opens with the same passphrase", lambda: opens(backup, good))
    attempt("the copy has the content", lambda: ((point / name).read_text() == text and (point / "link").is_symlink(), ""))
    attempt("close the copy", lambda: (modes.detach(backup), ""))
    config = modes.cipher(backup) / "gocryptfs.conf"
    data = json.loads(config.read_text())
    key = data["EncryptedKey"]
    data["EncryptedKey"] = ("B" if key[0] == "A" else "A") + key[1:]
    config.chmod(0o600)
    config.write_text(json.dumps(data))

    def damaged():
        try:
            modes.attach(backup, good)
        except subprocess.CalledProcessError as exc:
            return not modes.wrong_passphrase(exc), exc.stderr.decode()
        return False, "opened"

    attempt("a damaged configuration is not called a wrong passphrase", damaged)


def guardian(vault, point, password):
    """A second process opens the workspace as the supervisor does, and is killed."""
    lock = vault.with_name(".lock")
    code = ("import sys, time; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import modes_linux as m\n"
            "root = Path(sys.argv[2]); m.root = lambda: root\n"
            "with m.lock(root / '.lock'), m.guardian(m.vault(), root / '.lock'):\n"
            "    m.attach(m.vault(), sys.stdin.buffer.readline().strip()); print('open', flush=True); time.sleep(60)\n")
    command = [sys.executable, "-c", code, str(SCRIPTS), str(vault.parent)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as supervisor:
        supervisor.stdin.write(password + b"\n")
        supervisor.stdin.flush()
        said = supervisor.stdout.readline().strip()
        was_open = bool(modes.mounted(vault))
        supervisor.kill()
    end = time.monotonic() + 40
    while (modes.mounted(vault) or modes.keepers(vault)) and time.monotonic() < end:
        time.sleep(0.2)
    passed = said == b"open" and was_open and lock.exists() and not modes.mounted(vault) and not modes.keepers(vault)
    return passed, f"{said.decode()} {was_open} {modes.mounted(vault)} {modes.keepers(vault)}"


def unreadable_stream(stream):
    try:
        stream.seek(0)
        return not os.pread(stream.fileno(), 10, 0), "read"
    except OSError as exc:
        return True, number(exc.errno)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workspace", action="store_true")
    parser.add_argument("--denied", action="store_true")
    options = parser.parse_args()
    if not sys.platform.startswith("linux"):
        sys.exit("Linux only")
    print(f"Linux {os.uname().release}, Python {sys.executable}")
    try:
        modes.prepare("offline")
        refusal = None
    except modes.Problem as exc:
        refusal = exc
    if options.denied:
        check("this system refuses the lock, and Studio says so", refusal and refusal.key == "namespace", refusal and refusal.detail)
        code = subprocess.run([*modes.command(sys.executable, "offline"), "-c", "print('started')"], capture_output=True)
        check("the app does not start", code.returncode == modes.LOCK_FAILED and not code.stdout, code.returncode)
    else:
        check("prepare for Offline", refusal is None, refusal and refusal.detail)
        if refusal is None:
            network()
            worker()
        if modes.tool("gocryptfs"):
            workspace()
        elif options.workspace:
            check("gocryptfs is installed", False)
        else:
            print("NOT RUN  encrypted workspace: gocryptfs is not installed")
    failed = RESULTS.count(False)
    print(f"{len(RESULTS)} checks, {failed} failed")
    sys.exit(1 if failed or not RESULTS else 0)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--inside"]:
        inside(json.loads(sys.argv[2]))
    elif sys.argv[1:2] == ["--grandchild"]:
        grandchild()
    else:
        main()
