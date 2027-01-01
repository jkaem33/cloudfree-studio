"""Proves the Windows lock, the relay and the encrypted workspace on a real Windows. For CI (windows-latest).

    python scripts/ci/modes_windows_check.py                the lock, the relay, the server, the download worker, and the
                                                            workspace if this Windows has BitLocker
    python scripts/ci/modes_windows_check.py --workspace    the same, but a missing BitLocker is a failure

Run it with the interpreter that has `studio_server` installed. The workspace part changes the computer (a folder below
%ProgramData%, scheduled tasks, a virtual disk) and removes it again, so it runs only with administrator rights and with
CI set in the environment.

Exit code 0 only if every check that ran has passed. What could not run is listed as NOT TESTED at the end.
"""

import argparse
import contextlib
import http.client
import http.server
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import modes_windows as modes  # noqa: E402

guard = modes.guard
ME = str(Path(__file__).resolve())
# Only from outside the container, to show that the probes mean something: a name with a TCP connection, and a resolver
# that answers a question over UDP.
PUBLIC, RESOLVER = "github.com", "8.8.8.8"
RESULTS, MISSING = [], []


def check(name, passed, detail=""):
    RESULTS.append(bool(passed))
    print(f"{'ok  ' if passed else 'FAIL'}  {name}" + (f"  [{detail}]" if detail != "" else ""), flush=True)


def attempt(name, function):
    """`function` returns (passed, detail). An exception is a failure, never a skipped check."""
    try:
        check(name, *function())
    except Exception as exc:  # noqa: BLE001
        check(name, False, f"{type(exc).__name__}: {exc}")


def missing(name, why):
    MISSING.append(name)
    print(f"NOT TESTED  {name}  [{why}]", flush=True)


class Echo(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen = 0

    def do_GET(self):
        type(self).seen += 1
        self.send_response(200)
        self.send_header("Connection", "close")
        self.end_headers()
        for number in range(5):
            self.wfile.write(b"data: %d\n\n" % number)
            time.sleep(0.2)
        self.close_connection = True

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def web(address):
    handler = type("Handler", (Echo,), {"seen": 0})
    server = http.server.ThreadingHTTPServer((address, 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1], handler


# ---- inside the container ---------------------------------------------------------------
def code_of(function):
    """What Windows answers: 0 = it worked, "timeout" = no answer, else the number of the error."""
    try:
        function()
        return 0
    except TimeoutError:
        return "timeout"
    except OSError as exc:
        return getattr(exc, "winerror", None) or exc.errno


def send(family, kind, target, port):
    with socket.socket(family, kind) as probe:
        probe.settimeout(4)
        probe.connect((target, port))
        if kind == socket.SOCK_DGRAM:
            probe.send(b"x")


def ask(target, port=53):
    """Asks a name server for a name over UDP and returns the number of bytes in its answer."""
    question = b"\x12\x34\x01\x00\x00\x01" + b"\0" * 6 + b"\x06github\x03com\0" + b"\0\x01\0\x01"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.settimeout(4)
        probe.sendto(question, (target, port))
        return len(probe.recvfrom(2000)[0])


def program(command):
    """Exit code of a program started in here. It inherits the lock."""
    return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=60, creationflags=0x08000000).returncode


def commands(url):
    system = Path(os.environ["SystemRoot"]) / "System32"
    curl = [str(system / "curl.exe"), "--silent", "--noproxy", "*", "--max-time", "8", url]
    shell = str(system / r"WindowsPowerShell\v1.0\powershell.exe")
    fetch = f"$p = $null; try {{ $c = New-Object Net.WebClient; $c.Proxy = $p; [void]$c.DownloadString('{url}'); exit 0 }} catch {{ exit 9 }}"
    return {"curl.exe": curl, "cmd and curl.exe": [str(system / "cmd.exe"), "/d", "/c", *curl],
            "powershell": [shell, "-NoProfile", "-NonInteractive", "-Command", fetch]}


def refuses(function):
    """True if `function` ends with a PermissionError. Its answer is not passed on."""
    try:
        function()
        return False
    except PermissionError:
        return True


def try_(function):
    try:
        return function()
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"


def probe():
    """Runs inside. Writes what happened; the outside judges it."""
    given = json.loads(os.environ["CHECK"])
    modes.use_folder(given["temp"])
    api, found = guard.win32(), {}
    found["token"] = api.token()
    found["nul before"] = try_(lambda: program([sys.executable, "-I", "-c", ""]))
    guard.null_device()
    tcp, udp = socket.SOCK_STREAM, socket.SOCK_DGRAM
    places = {"IPv4": (socket.AF_INET, "192.0.2.1", 443), "IPv6": (socket.AF_INET6, "2001:db8::1", 443),
              "public": (socket.AF_INET, given["public"], 443), "own LAN address": (socket.AF_INET, given["lan"], given["port"]),
              "127.0.0.1 outside": (socket.AF_INET, "127.0.0.1", given["port"])}
    found["send"] = {f"{name} {word}": code_of(lambda f=family, k=kind, t=target, p=port: send(f, k, t, p))
                     for name, (family, target, port) in places.items() for word, kind in (("TCP", tcp), ("UDP", udp))}
    found["answer over UDP"] = try_(lambda: ask(RESOLVER))
    found["dns"] = {name: code_of(lambda n=name: socket.getaddrinfo(n, 443)) for name in (PUBLIC, "www.python.org")}
    found["programs"] = {f"{name} {where}": try_(lambda c=command: program(c)) for where, host in (("LAN", given["lan"]), ("local", "127.0.0.1"))
                         for name, command in commands(f"http://{host}:{given['port']}/").items()}
    found["own loopback"] = try_(guard.loopback_works)

    # A second process in the same container, as llama-server is one
    line = "import socket\ns = socket.create_server(('127.0.0.1', 0))\nprint(s.getsockname()[1], flush=True)\nc = s.accept()[0]\nc.sendall(b'hi')\n"
    with subprocess.Popen([sys.executable, "-I", "-c", line], stdout=subprocess.PIPE) as child:
        def talk():
            port = int(child.stdout.readline())
            with socket.create_connection(("127.0.0.1", port), timeout=8) as client:
                return client.recv(2).decode()
        found["other process"] = try_(talk)
        found["sockets"] = try_(guard.sockets)
        found["process list"] = try_(lambda: len(api.processes()))
        found["job list"] = try_(lambda: len(api.job_processes()))
        child.kill()
    found["check_sandbox"] = try_(guard.check_sandbox)

    # A program of the server that starts others itself (`compatibility.smoke`) gets `nul` as its stream for errors
    nested = ("import os, subprocess, sys\nsys.path.insert(0, sys.argv[1])\nimport modes_windows as m\nm.guard.null_device(2)\n"
              "sys.exit(subprocess.run([sys.executable, '-I', '-c', 'import sys; sys.stdin.read(); print(1); sys.exit(7)'], "
              "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode)")
    found["nested nul"] = try_(lambda: program([sys.executable, "-IB", "-c", nested, str(SCRIPTS)]))

    # What the server needs besides the network
    import asyncio
    import asyncio.windows_utils as pipes

    async def output():
        process = await asyncio.create_subprocess_exec(sys.executable, "-I", "-c", "print(input()[::-1])",
                                                       stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        return (await asyncio.wait_for(process.communicate(b"abc\n"), 20))[0].decode().strip()

    def folder():
        with tempfile.TemporaryDirectory(dir=given["temp"]) as name:
            (Path(name) / "file").write_text("x")
        return "ok"

    found["folder before"] = try_(folder)
    guard.open_new_folders()
    pipes._winapi = modes.LocalPipes(pipes._winapi)
    found["folder"], found["asyncio pipes"] = try_(folder), try_(lambda: asyncio.run(output()))
    found["read private file"] = try_(lambda: Path(given["private"]).read_text())
    found["write outside"] = try_(lambda: Path(given["private"] + ".new").write_text("x"))
    found["read program"] = try_(lambda: len(Path(ME).read_bytes()) > 0)
    Path(given["answer"]).write_text(json.dumps(found))


def relay():
    """Runs inside: a small server behind the relay. Ends with 75 when it is asked to."""
    given = json.loads(os.environ["CHECK"])
    modes.use_folder(given["temp"])
    _, port, _ = web("127.0.0.1")
    modes.Inside(given["pipe"], lambda: port)
    while not Path(given["end"]).exists():
        time.sleep(0.1)
    os._exit(75)


def worker():
    """Runs in the container for downloads, as model_worker.py does. No request is made."""
    sys.path.insert(0, str(SCRIPTS))
    import model_worker

    model_worker.isolate()
    given = json.load(sys.stdin)
    context = ssl.create_default_context(cafile=model_worker.CERTIFICATES)
    found = {"token": guard.win32().token(), "certificates": len(context.get_ca_certs()),
             "verifies": context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname, "cafile": model_worker.CERTIFICATES,
             "bundle": len(ssl.create_default_context(cafile=modes.ca_file()).get_ca_certs()) if modes.ca_file() else None,
             "read data": try_(lambda: Path(given["private"]).read_text()),
             "local": code_of(lambda: send(socket.AF_INET, socket.SOCK_STREAM, "127.0.0.1", given["port"])),
             "lan": code_of(lambda: send(socket.AF_INET, socket.SOCK_STREAM, given["lan"], given["port"]))}
    print(json.dumps(found), flush=True)
    sys.exit(11)


# ---- outside ------------------------------------------------------------------------------
def start(part, given, sid):
    nothing = os.open(os.devnull, os.O_RDONLY)
    try:
        env = {**os.environ, "CHECK": json.dumps(given), "STUDIO_OUTSIDE_PORT": str(given.get("port", "")),
               "STUDIO_LOOK": given.get("look", "")}
        return modes.host().start([sys.executable, "-IB", ME, "--part", part], env, SCRIPTS, sid, [], nothing, 1, 2)
    finally:
        os.close(nothing)


def lan_address():
    """The address of this computer in its network. Connecting a UDP socket sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 443))
        return probe.getsockname()[0]


def web_with_mailboxes(addresses):
    """`web`, and a socket for datagrams at the same port of each address. Windows keeps some ports back for UDP only, so a
    port that is free for the server may be refused there (WinError 10013): then another one."""
    for _ in range(50):
        server, port, handler = web("0.0.0.0")
        mailboxes = []
        try:
            for address in addresses:
                mailboxes.append(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
                mailboxes[-1].bind((address, port))
                mailboxes[-1].settimeout(1)
            return server, port, handler, mailboxes
        except OSError as exc:
            print(f"      port {port} is not free for UDP: {exc}")
            for mailbox in mailboxes:
                mailbox.close()
            server.shutdown()
            server.server_close()
    raise RuntimeError("no port that is free for TCP and UDP")


def check_lock(work, box, sid):
    lan, public = lan_address(), socket.getaddrinfo(PUBLIC, 443, socket.AF_INET)[0][4][0]
    server, port, handler, mailboxes = web_with_mailboxes((lan, "127.0.0.1"))
    private = work / "private.txt"
    private.write_text("only for this user")
    answer = box / "answer.json"
    # From outside everything works. Without this, a refusal inside would prove nothing.
    check("outside: public address", code_of(lambda: send(socket.AF_INET, socket.SOCK_STREAM, public, 443)) == 0, public)
    for name, command in commands(f"http://{lan}:{port}/").items():
        attempt(f"outside: {name}", lambda c=command: ((code := program(c)) == 0, code))
    resolver = try_(lambda: ask(RESOLVER))
    if type(resolver) is not int:
        missing("an answer over UDP from a public address", f"this network does not let it through even outside: {resolver}")

    def arrived():
        count = 0
        for mailbox in mailboxes:
            with contextlib.suppress(TimeoutError):
                while mailbox.recv(10):
                    count += 1
        return count

    for target in (lan, "127.0.0.1"):
        send(socket.AF_INET, socket.SOCK_DGRAM, target, port)
    before = handler.seen
    check("outside: own addresses", before == 3 and (count := arrived()) == 2, f"{lan}, {before} requests, {count} datagrams")

    questions = modes.Listener(sid)
    child = start("probe", dict(temp=str(box), lan=lan, port=port, public=public, private=str(private), answer=str(answer),
                                look=questions.address), sid)
    modes.answer(questions, child)
    try:
        code = child.wait(400)
    finally:
        child.close()
        questions.close()
    check("a program runs in the container", code == 0 and answer.is_file(), code)
    if not answer.is_file():
        return
    found = json.loads(answer.read_text())
    print(json.dumps(found, indent=2), flush=True)
    check("inside: container without capabilities", found["token"] == [True, sid, []], found["token"])
    for name, code in found["send"].items():
        # Windows refuses TCP at once, or drops what goes to this computer without a word. It always drops UDP without a
        # word, and `send` reports success. So for UDP only what arrived and what was answered says something, see below.
        if name.endswith("UDP"):
            print(f"      send reports for {name}: {code}")
            continue
        local = "LAN" in name or "127.0.0.1" in name
        good = code == guard.WSAEACCES or local and code == "timeout" or "IPv6" in name and code in guard.NO_NETWORK
        check(f"inside: no {name}", good, code)
    for name, code in found["dns"].items():
        check(f"inside: no name lookup for {name}", code != 0, code)
    for name, code in found["programs"].items():
        check(f"inside: no connection by {name}", type(code) is int and code != 0, code)
    count = arrived()
    check("nothing arrived from inside, TCP or UDP", handler.seen == before and not count, [handler.seen - before, count])
    for mailbox in mailboxes:
        mailbox.close()
    if type(resolver) is int:
        check("inside: no answer over UDP from a public address, outside there is one", type(found["answer over UDP"]) is not int,
              f"outside {resolver} bytes, inside {found['answer over UDP']}")
    print(f"      nul before the change: {found['nul before']}")
    check("inside: a program started by a program can use nul", found["nested nul"] == 7, found["nested nul"])
    check("inside: own loopback", found["own loopback"] is None, found["own loopback"])
    check("inside: loopback to another process of the container", found["other process"] == "hi", found["other process"])
    check("inside: check_sandbox", found["check_sandbox"] is None, found["check_sandbox"])
    check("inside: connections of the processes", isinstance(found["sockets"], list) and found["sockets"][0] >= 2
          and found["sockets"][1] == [], found["sockets"])
    print(f"      process list: {found['process list']}, job list: {found['job list']}, folder before the change: {found['folder before']}")
    check("inside: new folders can be used", found["folder"] == "ok", found["folder"])
    check("inside: output of programs in asyncio", found["asyncio pipes"] == "cba", found["asyncio pipes"])
    for name in ("read private file", "write outside"):
        check(f"inside: cannot {name}", str(found[name]).startswith("PermissionError"), found[name])
    check("inside: can read its programs", found["read program"] is True, found["read program"])

    # The check itself must fail outside: it would otherwise prove nothing.
    os.environ["STUDIO_OUTSIDE_PORT"] = str(port)
    check("outside: check_sandbox refuses", str(try_(guard.check_sandbox)).startswith("RuntimeError"))
    server.shutdown()


def request(port, method="GET", path="/", body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    try:
        connection.request(method, path, body, headers or {})
        answer = connection.getresponse()
        return answer.status, answer.read()
    finally:
        connection.close()


def check_relay(box, sid):
    window, listener, end = modes.loopback_listener(0), modes.Listener(sid), box / "end"
    port = window.getsockname()[1]
    child = start("relay", dict(temp=str(box), pipe=listener.address, end=str(end)), sid)
    outside = modes.Outside(window, listener)

    def ready():
        for _ in range(100):
            with contextlib.suppress(OSError, http.client.HTTPException):
                return request(port, "POST", "/", b"x") == (200, b"x"), ""
            time.sleep(0.2)
        return False, f"{outside.failed}, exit code {child.wait(0)}"

    def large():
        body = os.urandom(100_000_000)
        begin = time.monotonic()
        return request(port, "POST", "/", body) == (200, body), f"100 MB in {time.monotonic() - begin:.1f} s"

    def stream():
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        connection.request("GET", "/")
        answer, times = connection.getresponse(), []
        while line := answer.readline():
            if line.startswith(b"data"):
                times.append(time.monotonic())
        return len(times) == 5 and times[-1] - times[0] > 0.4, f"{times[-1] - times[0]:.2f} s"

    def many():
        bodies, results = [os.urandom(1_000_000 + n) for n in range(20)], {}
        threads = [threading.Thread(target=lambda n=n: results.update({n: request(port, "POST", "/", bodies[n])[1]})) for n in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        return results == dict(enumerate(bodies)), len(results)

    def half():
        """The client ends its side first and still gets the whole answer."""
        with socket.create_connection(("127.0.0.1", port), timeout=30) as client:
            client.sendall(b"POST / HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: 5\r\n\r\nhello")
            client.shutdown(socket.SHUT_WR)
            got = b""
            while data := client.recv(65536):
                got += data
        return got.endswith(b"hello"), len(got)

    def stranger():
        """A program outside the container that opens the pipe is not taken for the server."""
        with contextlib.suppress(OSError):
            with guard.connect_pipe(listener.address, 1) as pipe:
                pipe.settimeout(3)
                return pipe.recv(4) == b"", "closed"
        return True, "refused"

    try:
        attempt("relay: first request", ready)
        for name, function in (("a body of 100 MB", large), ("a stream arrives piece by piece", stream), ("20 at once", many),
                               ("half-closed connection", half), ("a program from outside", stranger), ("still works", ready)):
            attempt(f"relay: {name}", function)
        end.touch()
        code = child.wait(30)
        check("exit code comes through", code == 75, code)
    finally:
        child.close()
        listener.close()
        window.close()


def check_job(box, sid):
    """Closing the job ends the program at once, as it does when `serve` itself is ended."""
    child = start("relay", dict(temp=str(box), pipe=r"\\.\pipe\none", end=str(box / "never")), sid)
    check("the program runs", child.wait(1) is None)
    pid = child.pid
    child.close()
    time.sleep(1)
    check("nothing outlives the job", all(p.pid != pid for p in modes.host().processes()))


def check_server(work):
    """The real server, started as the app does it."""
    home = work / "home"
    static = home / "static"  # the server may read only its own folders
    home.mkdir()
    static.mkdir()
    (static / "index.html").write_text("<title>Studio</title>")
    with modes.loopback_listener(0) as free:
        port = free.getsockname()[1]
    key, token = secrets.token_hex(32), secrets.token_hex(32)
    keep = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_")}
    env = {**keep, "STUDIO_UNIFIED": "1", "STUDIO_MODE": "offline", "STUDIO_PORT": str(port), "STUDIO_HOME": str(home), "STUDIO_STATIC_DIR": str(static),
           "STUDIO_ENTERPRISE_KEY": key, "STUDIO_SHUTDOWN_TOKEN": token, "STUDIO_POLICY_CHECKED": "forged"}
    command = [sys.executable, "-IB", str(SCRIPTS / "modes_windows.py"), "serve"]
    log = work / "server.txt"
    with log.open("wb") as output, subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=output) as server:
        def ready():
            answer = None
            for _ in range(240):
                if server.poll() is not None:
                    return False, f"exit code {server.returncode}"
                with contextlib.suppress(OSError, http.client.HTTPException):
                    answer = request(port, "GET", "/api/status", None, {"Cookie": f"studio_session={key}"})
                    if answer[0] == 200:
                        return "models" in json.loads(answer[1]), f"{len(answer[1])} bytes"
                time.sleep(0.5)
            return False, answer

        attempt("serve: the real server answers through the relay", ready)
        attempt("serve: no answer without the session", lambda: ((a := request(port, "GET", "/api/status"))[0] in (401, 403), a[0]))
        attempt("serve: another Host is refused", lambda: (
            (a := request(port, "GET", "/api/status", None, {"Cookie": f"studio_session={key}", "Host": "evil.example"}))[0] >= 400, a[0]))
        attempt("serve: clean end on request", lambda: ((a := request(port, "POST", "/api/app/shutdown", b"", {
            "Cookie": f"studio_session={key}", "X-Studio-Shutdown-Token": token, "Origin": f"http://127.0.0.1:{port}"}))[0] in (200, 202), a[0]))
        try:
            code = server.wait(60)
        except subprocess.TimeoutExpired:
            server.kill()
            code = "did not end"
        check("serve: exit code of the server", code == 0, code)
    print(log.read_text(errors="replace")[-4000:], flush=True)

    refused = subprocess.run(command, env={**env, "STUDIO_MODE": "standard"}, capture_output=True, timeout=60)
    check("serve: refuses a mode without a lock", refused.returncode == modes.REFUSED, refused.stderr.decode(errors="replace").strip())
    refused = subprocess.run(command, env={**env, "STUDIO_MODE": "enterprise"}, capture_output=True, timeout=60)
    check("serve: refuses Enterprise without the volume", refused.returncode == modes.REFUSED, refused.stderr.decode(errors="replace").strip())


class Sink:
    def __init__(self):
        self.data = bytearray()

    def settimeout(self, _):
        pass

    def sendall(self, data):
        self.data += data


def check_worker(work):
    server, port, handler = web("0.0.0.0")
    private, sink, stop = work / "private.txt", Sink(), threading.Event()
    job = json.dumps(dict(private=str(private), port=port, lan=lan_address())).encode()
    command = [sys.executable, "-ISB", ME, "--part", "worker"]
    code = modes.run_worker(command, {"PATH": os.defpath}, sink, job, stop)
    check("worker: exit code comes through", code == 11, code)
    if not sink.data:
        return
    found = json.loads(sink.data)
    print(json.dumps(found, indent=2), flush=True)
    check("worker: only the capability for the internet", found["token"][0] and found["token"][2] == [modes.INTERNET_CLIENT], found["token"])
    check("worker: HTTPS with the certificates that come with Studio", found["verifies"] and found["cafile"] == modes.ca_file()
          and found["certificates"] == found["bundle"] > 0, f"{found['certificates']} certificates, {found['bundle']} in the package")
    check("worker: cannot read the data of Studio", str(found["read data"]).startswith("PermissionError"), found["read data"])
    check("worker: cannot reach this computer", found["local"] != 0 and found["lan"] != 0 and handler.seen == 0, [found["local"], found["lan"]])
    check_audit()
    threading.Timer(1, stop.set).start()
    begin = time.monotonic()
    code = modes.run_worker([sys.executable, "-ISB", "-c", "import time; time.sleep(60)"], {"PATH": os.defpath}, Sink(), b"{}", stop)
    check("worker: is stopped", code == 1 and time.monotonic() - begin < 30, f"{time.monotonic() - begin:.1f} s")
    server.shutdown()


def check_audit():
    """The look at the connections finds one that leaves this computer. Only the container for downloads can have one."""
    public = socket.getaddrinfo(PUBLIC, 443, socket.AF_INET)[0][4][0]
    line = f"import socket, time; s = socket.create_connection(('{public}', 443), 20); print('open', flush=True); time.sleep(60)"
    (take, give), nothing = os.pipe(), os.open(os.devnull, os.O_RDONLY)
    child = modes.host().start([sys.executable, "-ISB", "-c", line], modes.system_environment(), SCRIPTS, modes.container("worker"),
                               [modes.INTERNET_CLIENT], nothing, give, 2)
    try:
        os.close(give)
        check("audit: a connection to the outside is open", os.read(take, 100).strip() == b"open")
        count, found = modes.connections(child)
        check("audit: it is found", count >= 1 and {"pid": child.pid, "protocol": "TCP"} in found, [count, found])
    finally:
        child.close()
        os.close(take)
        os.close(nothing)


def check_guardian(work):
    """The second process outlives a supervisor that is killed, and ends by itself."""
    code = ("import sys, time; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import modes_windows as m\n"
            "with m.guardian(Path(sys.argv[2]) / 'none.vhdx', Path(sys.argv[2]) / '.lock'):\n"
            "    print('ready', flush=True); time.sleep(60)\n")

    def helpers():
        return {p.pid for p in modes.host().processes() if p.name.lower().startswith("python")}

    before = helpers()
    # While this process holds the lock, as a new supervisor would, the helper asks for it for about 5 seconds.
    with modes.lock(work / ".lock"):
        with subprocess.Popen([sys.executable, "-c", code, str(SCRIPTS), str(work)], stdout=subprocess.PIPE) as supervisor:
            check("guardian: starts", supervisor.stdout.readline().strip() == b"ready")
            supervisor.kill()
        time.sleep(1.5)
        left = helpers() - before
        check("guardian: outlives a killed supervisor", bool(left), len(left))
        end = time.monotonic() + 30
        while helpers() - before and time.monotonic() < end:
            time.sleep(0.2)
        check("guardian: leaves the rest to the new supervisor", not helpers() - before)


def check_files(work):
    system = Path(modes.host().system("drivers")) / "etc/hosts"
    attempt("trusted: a file of Windows", lambda: (modes.trusted(system) is True, system))
    attempt("trusted: a missing file", lambda: (modes.trusted(system.with_name("none")) is False, ""))
    for name in ("private.txt", "none"):  # also a missing one: this user could put it there
        check(f"trusted: not in a folder of this user ({name})", refuses(lambda n=name: modes.trusted(work / n)))
    own = work / "own"
    attempt("folder for one user", lambda: (modes.secure_folder(own) is None and modes.secure_folder(own) is None, modes.host().security(own).aces))
    with modes.lock(work / ".lock"):
        check("only one supervisor", str(try_(lambda: modes.lock(work / ".lock").__enter__())).startswith("BlockingIOError"))
    print(f"      locked: {modes.locked()}, idle: {modes.idle_seconds()}, edition: {modes.host().edition()}")


def powershell(text, timeout=600):
    """The text goes in through stdin and never onto a command line."""
    command = [modes.host().system(r"WindowsPowerShell\v1.0\powershell.exe"), "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "-"]
    # A block that spans lines needs an empty line after it when PowerShell reads from stdin
    result = subprocess.run(command, input=text.encode("ascii") + b"\n\n", capture_output=True, timeout=timeout)
    return result.returncode, (result.stdout + result.stderr).decode(errors="replace").strip()


def check_script():
    """Does Windows PowerShell understand the script, and the one inside it?"""
    file = str(SCRIPTS / modes.SETUP)
    code, output = powershell(
        "$e = $null; $t = $null; "
        f"$a = [Management.Automation.Language.Parser]::ParseFile('{file}', [ref]$t, [ref]$e); $n = $e.Count; $e | Out-String; "
        "$s = $a.FindAll({ param($x) $x -is [Management.Automation.Language.AssignmentStatementAst] -and "
        "$x.Left.Extent.Text -eq '$TaskScript' }, $true)[0].Right.Expression.Value; "
        "[void][Management.Automation.Language.Parser]::ParseInput($s, [ref]$t, [ref]$e); $e | Out-String; "
        "if ($s.Length -lt 1000) { exit 3 }; exit ($n + $e.Count)")
    check("setup script: PowerShell 5.1 can read it", code == 0, output or code)


def check_disk(work):
    """A real VHDX, without BitLocker: is it recognized, and does Windows hold it while it is attached?"""
    disk, child, steps = work / "disk.vhdx", work / "child.vhdx", work / "diskpart.txt"
    steps.write_text(f'create vdisk file="{disk}" maximum=64 type=expandable\ncreate vdisk file="{child}" parent="{disk}"\n')
    made = subprocess.run([modes.host().system("diskpart.exe"), "/s", str(steps)], capture_output=True)
    if not (disk.exists() and child.exists()):
        return check("virtual disk", False, made.stdout.decode(errors="replace"))
    check("backup: a real virtual disk is valid", modes.valid(disk))
    check("backup: one that depends on another file is not", not modes.valid(child))
    copy = work / "copy.vhdx"
    modes.copy(disk, copy)
    check("backup: the copy is the same and keeps its first day", modes.fingerprint(copy) == modes.fingerprint(disk)
          and abs(modes.created(copy) - modes.created(disk)) < 1)
    check("a detached file is free", modes.mounted(disk) is None)
    code, output = powershell(f"Mount-DiskImage -ImagePath '{disk}' -NoDriveLetter | Out-Null; exit 0")
    check("an attached file is in use", modes.mounted(disk) is not None, output or code)
    powershell(f"Dismount-DiskImage -ImagePath '{disk}' | Out-Null; exit 0")
    check("and free again", modes.mounted(disk) is None)


def setup(action, answer, extra=""):
    """The real script, with the question for the passphrase answered."""
    host = modes.host()
    question = ("function Read-Host { param([Parameter(Position=0)]$Prompt, [switch]$AsSecureString) if ($AsSecureString) { "
                f"$s = New-Object Security.SecureString; foreach ($c in '{answer}'.ToCharArray()) {{ $s.AppendChar($c) }}; return $s }} "
                f"else {{ return '{answer}' }} }}; ")
    return powershell(question + f"& '{SCRIPTS / modes.SETUP}' -Action {action} -UserSid {host.user_sid()} "
                      f"-ContainerSid {modes.container('enterprise')} -Language en {extra}; exit $LASTEXITCODE")


def check_workspace(work, required):
    code, output = powershell("if (Get-Command Enable-BitLocker -ErrorAction SilentlyContinue) { exit 0 }; exit 5")
    if code:
        missing("workspace with BitLocker (create, tasks, unlock, detach, restore, remove)", "this Windows has no BitLocker cmdlets")
        return check("BitLocker is there", False, output) if required else None
    image, secret = modes.vault(), secrets.token_urlsafe(24)
    if image.parent.exists():
        return check("workspace: the computer is clean", False, image.parent)
    code, output = setup("Create", secret)
    check("workspace: created", code == 0 and image.is_file(), output if code else "")
    if code:
        return
    try:
        state = modes.task(image, "Attach")
        check("workspace: attached and locked", state["ok"] and state["lock"] == "Locked", state)
        mount = modes.host().drive(state["letter"])
        check("workspace: not readable while locked", not modes.host().readable(mount))
        check("workspace: serve refuses it while locked", refuses(lambda: modes.ready(mount)))
        code, output = powershell(f"$s = New-Object Security.SecureString; foreach ($c in '{secret}'.ToCharArray()) {{ $s.AppendChar($c) }}; "
                                  f"Unlock-BitLocker -MountPoint '{state['letter']}:' -Password $s | Out-Null; exit 0")
        now = modes.task(image, "Attach")
        attempt("workspace: encrypted, protected, unlocked", lambda: (modes.verify(now, state, mount) is None, now))
        attempt("workspace: open only to this user, SYSTEM and the container", lambda: (modes.ready(mount) is None, output))
        (mount / "old.txt").write_text("x")
        # As after a restore on another computer: the list names somebody else. The task must leave that as it is.
        # Not with icacls: it refuses a SID that no account on this computer has.
        def rewrite(change):
            return powershell(f"$p = '{mount}'; $s = [IO.Directory]::GetAccessControl($p); "
                              f"$t = $s.GetSecurityDescriptorSddlForm('Access'); $s.SetSecurityDescriptorSddlForm({change}, 'Access'); "
                              "[IO.Directory]::SetAccessControl($p, $s); $t; exit 0")

        mine, other = modes.host().user_sid(), "S-1-5-21-1-2-3-1001"
        # Windows writes the built-in administrator as LA instead of its SID
        _, before = rewrite(f"$t.Replace(';;;LA)', ';;;{mine})').Replace('{mine}', '{other}')")
        aces = modes.host().security(mount).aces
        check("workspace: the list names another account", other in {a.sid for a in aces} and mine not in {a.sid for a in aces}, before)
        check("workspace: with the list of another account it is refused", refuses(lambda: modes.ready(mount)), aces)
        modes.task(image, "Attach")
        check("workspace: the task gives no rights away", refuses(lambda: modes.ready(mount)), modes.host().security(mount).aces)
        _, output = rewrite(f"$t.Replace('{other}', '{mine}')")
        attempt("workspace: open to this user again", lambda: (modes.ready(mount) is None, output))
        modes.allow(mount, modes.container("enterprise"), modes.MODIFY, whole_drive=True)
        file = mount / "open.txt"
        with file.open("w") as stream:
            stream.write("x")
            check("workspace: an open file stops the ordinary detach", modes.detach(image) is False and modes.mounted(image) is not None)
            check("workspace: forced detach", modes.detach(image, force=True) is True and not modes.host().readable(mount))
            with contextlib.suppress(OSError):
                stream.close()
        modes.task(image, "Attach")
        code = modes.guard_volume(image, work / ".guard", io.BytesIO())
        check("workspace: closed after the supervisor was killed", code == 0 and modes.mounted(image) is None, code)
        code, output = powershell(f"(Get-ScheduledTask -TaskPath '\\Cloudfree Studio\\' -TaskName 'Eject-{modes.host().user_sid()}').Triggers[0].Subscription")
        check("workspace: signing out ejects it (the trigger is there)", "EventID=7002" in output, output)
        code, output = powershell("(Get-WinEvent -ListProvider Microsoft-Windows-Winlogon).Events | "
                                  "Where-Object { $_.Id -eq 7002 } | ForEach-Object { $_.Template }")
        check("workspace: Windows knows this event and its user", "UserSid" in output, output)
        check("workspace: this user cannot replace the scripts", modes.trusted(image.parent / "tasks.ps1"))
        backup = work / "Backup.vhdx"
        modes.copy(image, backup)
        code, output = setup("Restore", secret, f"-Source '{backup}'")
        check("workspace: restored", code == 0 and len(list(image.parent.glob("Replaced-*.vhdx"))) == 1
              and modes.fingerprint(image) == modes.fingerprint(backup), output if code else "")
    finally:
        code, output = setup("Remove", "no", "-DeleteWorkspace")
        check("workspace: removed, the file stays without the typed word", code == 0 and image.is_file()
              and not (image.parent / "tasks.ps1").exists(), output if code else "")
        check("workspace: the tasks are gone", str(try_(lambda: modes.task(image, "Attach"))).startswith("Problem"))
        code, output = setup("Remove", "DELETE", "-DeleteWorkspace")
        check("workspace: deleted after the typed word", code == 0 and not image.exists(), output if code else "")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--part", choices=("probe", "relay", "worker"))
    parser.add_argument("--workspace", action="store_true")
    parser.add_argument("--installed", type=Path, help="only: may an administrator start this installed script?")
    options = parser.parse_args()
    if sys.platform != "win32":
        sys.exit("This check needs Windows")
    if options.installed:
        attempt("installed setup script: only administrators can change it", lambda: (modes.trusted(options.installed), ""))
        return 0 if all(RESULTS) else 1
    if options.part:
        return globals()[options.part]()

    work = Path(tempfile.mkdtemp(prefix="cloudfree-check-")).resolve()  # the runner's TEMP is a short name (RUNNER~1)
    box = work / "box"
    box.mkdir()
    try:
        sid = modes.container("offline")
        check("container: the same SID each time", sid == modes.container("offline") != modes.container("enterprise"), sid)
        for folder in modes.programs():
            print(f"      programs: {folder}", flush=True)
            attempt(f"rights: {folder.name}", lambda f=folder: (modes.allow(f, sid, modes.READ) is None, ""))
        attempt("rights: the working folder", lambda: (modes.allow(box, sid, modes.MODIFY) is None, ""))
        steps = [("lock", lambda: check_lock(work, box, sid)), ("relay", lambda: check_relay(box, sid)), ("job", lambda: check_job(box, sid)),
                 ("server", lambda: check_server(work)), ("worker", lambda: check_worker(work)), ("files", lambda: check_files(work)),
                 ("guardian", lambda: check_guardian(work)),
                 ("setup script", check_script)]
        if modes.ctypes.windll.shell32.IsUserAnAdmin() and os.environ.get("CI"):
            steps += [("virtual disk", lambda: check_disk(work)), ("workspace", lambda: check_workspace(work, options.workspace))]
        else:
            missing("virtual disk and workspace", "needs administrator rights and CI in the environment")
        for name, step in steps:
            print(f"\n== {name}", flush=True)
            try:
                step()
            except Exception as exc:  # noqa: BLE001
                check(name, False, f"{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(work, ignore_errors=True)  # only what this script made
    missing("unlocking in the dialog of Windows, by a person without administrator rights", "needs a person")
    missing("the prompt for an administrator", "this account already is one")
    missing("graphics cards (CUDA, Vulkan) inside the container", "the runner has none")
    print(f"\n{sum(RESULTS)} of {len(RESULTS)} checks passed, {len(MISSING)} not tested: {'; '.join(MISSING)}", flush=True)
    return 0 if RESULTS and all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
