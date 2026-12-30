"""Whose program is at the other end: only programs of the own account get an answer."""
import asyncio
import http.client
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from studio_server import guard_windows, peer, platform_support, security
from studio_server.peer import OTHER, OWN, UNKNOWN, account, same_account

CLIENT = "import socket, sys; s = socket.create_connection(('127.0.0.1', int(sys.argv[1]))); sys.stdin.read()"


@pytest.fixture
def server():
    with socket.create_server(("127.0.0.1", 0)) as s:
        yield s, s.getsockname()[1]


def test_a_program_of_this_account(server):
    """With the real table of this system."""
    s, port = server
    child = subprocess.Popen([sys.executable, "-c", CLIENT, str(port)], stdin=subprocess.PIPE)
    try:
        _, client = s.accept()
        assert account(*client, port) == OWN and same_account(*client, port)
        assert account("127.0.0.2", client[1], port) == OTHER
        assert account(*client, port + 1) == UNKNOWN and not same_account(*client, port + 1)  # nobody of us listens there
    finally:
        child.communicate()
    if sys.platform != "win32":  # there the table may still name the program that has left, which was ours
        assert account(*client, port) == OTHER  # hanging up is no way around


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() != 0, reason="only root can start a program as somebody else")
def test_a_program_of_another_account(server):
    s, port = server
    child = subprocess.Popen(["/usr/bin/env", "python3", "-c", CLIENT, str(port)], stdin=subprocess.PIPE, user=65534)
    try:
        _, client = s.accept()
        assert account(*client, port) == OTHER
        assert not platform_support.process_is_own_account(child.pid)
    finally:
        child.communicate()


@pytest.mark.parametrize("host,answer", [("testclient", UNKNOWN), ("", UNKNOWN), ("192.168.0.4", OTHER)])
def test_only_this_computer(host, answer):
    assert account(host, 50000, 8790) == answer and not same_account(host, 50000, 8790)


def test_linux_table(tmp_path, monkeypatch):
    monkeypatch.setattr(peer, "PROC", tmp_path)
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)
    row = "   1: {}:{} {}:{} {} 00000000:00000000 00:00000000 00000000 {} 0 1 1 0\n"
    v4, mapped, v6 = "0100007F", "0000000000000000FFFF00000100007F", "00000000000000000000000001000000"
    listening = (v4, "2256", "00000000", "0000", "0A", 501)

    def client(address, state, uid):
        return (address, "C350", address, "2256", state, uid)

    def table(*rows, name="tcp"):
        (tmp_path / name).write_text("  sl  local_address rem_address\n" + "".join(row.format(*r) for r in rows))

    def ask(host="127.0.0.1"):
        return account(host, 50000, 8790)

    with platform_support.simulate_os("linux"):
        table(listening, client(v4, "01", 501))
        assert ask() == OWN
        table(listening, client(v4, "01", 0))
        assert ask() == OWN  # root can do everything anyway
        table(listening, client(v4, "01", 502))
        assert ask() == OTHER
        # left at once: such a socket says uid 0
        table(listening, client(v4, "06", 0))
        assert ask() == OTHER
        table(listening, client(mapped, "01", 501), name="tcp6")
        assert ask() == OWN
        # the same port on another loopback address is somebody else
        table(client(v4, "01", 501), client(v6, "01", 502), name="tcp6")
        assert ask("::1") == OTHER
        # a table without our own port is the table of somebody else, for example of another network namespace
        table(client(v4, "01", 501))
        (tmp_path / "tcp6").unlink()
        assert ask() == UNKNOWN
        table((*listening[:5], 502), client(v4, "01", 501))
        assert ask() == UNKNOWN
        (tmp_path / "tcp").unlink()
        assert ask() == UNKNOWN
        table(("nonsense",) * 6)
        assert ask() == UNKNOWN


def test_nobody_is_refused_after_a_single_look(monkeypatch):
    """A row can be missing if the table changes while it is read."""
    answers = [OTHER, OWN]
    monkeypatch.setattr(peer, "_linux", lambda *_: answers.pop(0))
    with platform_support.simulate_os("linux"):
        assert account("127.0.0.1", 50000, 8790) == OWN and not answers


def test_mac(monkeypatch):
    now, asked = {}, []
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)

    def run(argv, **_):
        asked.append(argv)
        if isinstance(now["out"], Exception):
            raise now["out"]
        return SimpleNamespace(stdout=now["out"])

    monkeypatch.setattr(peer.subprocess, "run", run)
    listening = f"p{os.getpid()}\ncpython\nf8\nPTCP\nn127.0.0.1:8790\nTST=LISTEN\n"
    ours = listening + "f9\nPTCP\nn127.0.0.1:8790->127.0.0.1:50000\nTST=ESTABLISHED\n"
    browser = "p77\ncWebKit\nf5\nPTCP\nn{0}:50000->{0}:8790\nTST=ESTABLISHED\n"
    with platform_support.simulate_os("macos"):
        now["out"] = ours + browser.format("127.0.0.1")
        assert account("127.0.0.1", 50000, 8790) == OWN
        # only the sockets of the own account are asked for, also if root started Studio
        assert asked[0][1:7] == ["-w", "-nP", "-a", "-u", "501", "-iTCP:8790"]
        assert account("::1", 50000, 8790) == OTHER
        now["out"] = ours + browser.format("[::1]")
        assert account("::1", 50000, 8790) == OWN
        now["out"] = ours  # lsof shows no socket of another account
        assert account("127.0.0.1", 50000, 8790) == OTHER
        for broken in ("", browser.format("127.0.0.1"), FileNotFoundError(), subprocess.TimeoutExpired("lsof", 10)):
            now["out"] = broken
            assert account("127.0.0.1", 50000, 8790) == UNKNOWN


def test_windows(monkeypatch):
    address, table = guard_windows.ipaddress.ip_address, []
    api = SimpleNamespace(tcp=lambda: table, own_account=lambda pid: pid == 77)
    monkeypatch.setattr(guard_windows, "win32", lambda: api)
    loop, listening, established, waiting = address("127.0.0.1"), 2, 5, 7

    def row(state, port, remote, pid, host=loop):
        return guard_windows.Tcp(state, host, port, host, remote, pid)

    with platform_support.simulate_os("windows"):
        for state in (established, waiting):  # the second: it said that it is done and waits for the answer
            table[:] = [row(listening, 8790, 0, os.getpid()), row(established, 8790, 50000, os.getpid()), row(state, 50000, 8790, 77)]
            assert account("127.0.0.1", 50000, 8790) == OWN
            assert account("::1", 50000, 8790) == OTHER
        table[-1] = row(established, 50000, 8790, 78)
        assert account("127.0.0.1", 50000, 8790) == OTHER
        table[0] = row(listening, 8790, 0, 78)
        assert account("127.0.0.1", 50000, 8790) == UNKNOWN
        api.tcp = lambda: (_ for _ in ()).throw(guard_windows.failure("GetExtendedTcpTable", 5))
        assert account("127.0.0.1", 50000, 8790) == UNKNOWN


def test_a_warning_only_once(monkeypatch, caplog):
    monkeypatch.setattr(peer, "_warned", False)
    for _ in range(3):
        account("", 0, 0)
    assert len([r for r in caplog.records if r.name == "studio.peer"]) == 1


# ---- one look for each connection --------------------------------------------------------------------------------
def test_requests_of_a_connection_share_one_look(monkeypatch):
    looks = []
    monkeypatch.setattr(peer, "account", lambda *who: looks.append(who) or time.sleep(0.05) or OWN)

    async def run():
        link = peer.Connection(("127.0.0.1", 50000), ("127.0.0.1", 8790))
        first, *others = [asyncio.create_task(link.account()) for _ in range(5)]
        await asyncio.sleep(0.01)
        first.cancel()  # its client left; the others still wait for the same answer
        assert await asyncio.gather(*others) == [OWN] * 4 and await link.account() == OWN

    asyncio.run(run())
    assert looks == [("127.0.0.1", 50000, 8790)]


def test_a_new_connection_is_a_new_question(monkeypatch):
    """The same port may belong to another program a moment later. Through the real HTTP server."""
    import uvicorn

    answers, looks = [OWN, OTHER], []
    monkeypatch.setattr(peer, "account", lambda *who: looks.append(who) or answers[len(looks) - 1])

    async def app(scope, receive, send):
        assert scope["type"] == "http"
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"page"})

    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
        config = uvicorn.Config(security.LocalOnlyMiddleware(app, port), http=peer.protocol(), lifespan="off", log_config=None)
        web = uvicorn.Server(config)
        thread = threading.Thread(target=web.run, kwargs={"sockets": [s]}, daemon=True)
        thread.start()
        try:
            links = [http.client.HTTPConnection("localhost", port, timeout=20) for _ in range(2)]
            for link in links:
                link.sock = socket.create_connection(("127.0.0.1", port), timeout=20)
            seen = []
            for link in (links[0], links[0], links[1], links[0]):
                link.request("GET", "/")
                answer = link.getresponse()
                seen.append((answer.status, answer.read() == b"page", answer.headers["connection"]))
            assert seen == [(200, True, None), (200, True, None), (403, False, "close"), (200, True, None)]
            assert [who[2] for who in looks] == [port, port] and looks[0] != looks[1]
        finally:
            for link in links:
                link.close()
            web.should_exit = True
            thread.join(20)


# ---- the whole server --------------------------------------------------------------------------------------------
class Asking:
    """The app with a connection whose answer the test chooses."""

    def __init__(self, app, answer):
        self.app, self.answer = app, answer

    async def __call__(self, scope, receive, send):
        async def known():
            return self.answer

        if scope["type"] == "http":
            scope.setdefault("state", {})[peer.KEY] = SimpleNamespace(account=known)
        await self.app(scope, receive, send)


@pytest.fixture
def ask(client):
    from fastapi.testclient import TestClient

    def answer(who):
        return TestClient(Asking(client.app, who), base_url="http://localhost:8790", client=("127.0.0.1", 50000))

    return answer


def requests(app):
    for route in app.routes:
        for method in sorted(route.methods or ()):
            yield method, re.sub(r"\{\w+(:path)?\}", "x", route.path)


def test_another_account_gets_no_answer_anywhere(ask, client):
    other, seen = ask(OTHER), 0
    for method, path in requests(client.app):
        answer = other.request(method, path, headers={"X-Cloudfree-Lang": "en"})
        assert answer.status_code == 403, (method, path)
        assert method == "HEAD" or "Another account of this computer" in answer.text, (method, path)
        seen += 1
    assert seen > 250
    german = other.post("/api/chats", json={}, headers={"X-Cloudfree-Lang": "de"})
    assert german.json()["detail"].startswith("Ein anderes Konto") and german.headers["connection"] == "close"
    assert other.get("/v1/models").json()["error"]["code"] == "other_account"
    assert client.get("/api/chats").json() == []


def test_it_is_refused_before_its_text_is_read(client):
    async def run():
        async def nothing():
            pytest.fail("the body was read")

        sent = []

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "method": "POST", "path": "/api/chats", "query_string": b"", "client": ("127.0.0.1", 50000),
                 "server": ("127.0.0.1", 8790), "headers": [(b"host", b"localhost:8790")], "state": {}}
        await Asking(client.app, OTHER)(scope, nothing, send)
        return sent[0]["status"]

    assert asyncio.run(run()) == 403


CLOSED = [("GET", "/api/agent/runs/x"), ("POST", "/api/agent/runs"), ("POST", "/api/agent/runs/x/decide"), ("DELETE", "/api/agent/states"),
          ("GET", "/api/agent/runs/x/changes/x"), ("GET", "/api/wissen/durchsuchen"), ("POST", "/api/wissen/ordner"),
          ("GET", "/api/sources/search"), ("POST", "/api/sources/files"), ("POST", "/api/workspace/schedules"),
          ("POST", "/api/workspace/schedules/x/run"), ("GET", "/api/local-api/token"), ("POST", "/api/local-api/token"),
          ("PATCH", "/api/connections"), ("POST", "/api/connections/servers"), ("POST", "/api/connections/servers/x/start"),
          ("PUT", "/api/chats/x/connections"), ("POST", "/api/chats/x/calls/x")]


def test_a_system_that_does_not_say_it_locks_nobody_out(ask, client):
    unknown = ask(UNKNOWN)
    for path in ("/api/status", "/api/chats", "/api/agent", "/api/wissen", "/api/local-api", "/api/connections", "/api/workspace/schedules"):
        assert unknown.get(path).status_code == 200, path
    assert unknown.post("/api/chats", json={}).status_code in (200, 201)
    for method, path in CLOSED:
        body = {"name": "x", "command": "x", "enabled": True, "servers": [], "allow": True}
        answer = unknown.request(method, path, json=None if method == "GET" else body, headers={"X-Cloudfree-Lang": "en"})
        assert answer.status_code == 403 and "your account" in answer.json()["detail"], (method, path)
        # the same request is not refused if the system says it
        assert ask(OWN).request(method, path, json=None if method == "GET" else body).status_code != 403, (method, path)


def test_the_list_of_closed_routes_names_real_ones(client):
    found = list(requests(client.app))
    for method, start in security.PROVEN_ONLY:
        assert any(path.startswith(start) and method in ("", got) for got, path in found), (method, start)
    assert {(method, path) for method, path in found if path.startswith("/api/agent") and not security.proven_only(method, path)} == {("GET", "/api/agent")}
    assert security.proven_only("GET", "/API/agent/runs/x") and not security.proven_only("GET", "/api/workspace/schedules")


def test_connecting_programs_needs_it(client):
    client.headers["X-Cloudfree-Lang"] = "en"
    refused = client.patch("/api/connections", json={"enabled": True})
    assert refused.status_code == 403 and "your account" in refused.json()["detail"]
    chat = client.post("/api/chats").json()["id"]
    for method, path, body in (("POST", "/api/connections/servers", {"name": "x", "command": "x"}), ("POST", "/api/connections/import", {"text": "{}"}),
                               ("POST", "/api/connections/servers/x/start", None), ("PUT", f"/api/chats/{chat}/connections", {"servers": []}),
                               ("POST", f"/api/chats/{chat}/calls/x", {"allow": True})):
        assert client.request(method, path, json=body).status_code == 403, path
    assert client.get("/api/connections").json()["enabled"] is False


def somebody_else():
    """The start of a command that runs a program as another user, or a skip."""
    if sys.platform == "win32":
        pytest.skip("needs a second account")
    if os.getuid() == 0:
        words = [shutil.which("setpriv") or "", "--reuid=65534", "--clear-groups"]
    elif os.environ.get("CI"):  # never on the computer of a person
        words = [shutil.which("sudo") or "", "-n", "-u", "nobody"]
    else:
        pytest.skip("needs root")
    if not words[0] or not shutil.which("curl") or subprocess.run([*words, "true"], capture_output=True, stdin=subprocess.DEVNULL).returncode:
        pytest.skip("cannot start a program as somebody else")
    return words


@pytest.fixture(scope="module")
def studio(tmp_path_factory):
    """`python -m studio_server` as the person starts it, on a free port, with a folder of its own."""
    home = tmp_path_factory.mktemp("home")
    (home / "user").mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_")}
    env.update(HOME=str(home / "user"), USERPROFILE=str(home / "user"), LOCALAPPDATA=str(home / "user"), STUDIO_HOME=str(home), STUDIO_PORT="0",
               STUDIO_STATIC_DIR=str(home / "static"), PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    log = home / "out.txt"
    with log.open("wb") as out:
        process = subprocess.Popen([sys.executable, "-m", "studio_server"], env=env, cwd=home, stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=subprocess.STDOUT, **platform_support.popen_group_kwargs())
    try:
        end = time.monotonic() + 120
        while not (found := re.search(r"http://localhost:(\d+)", log.read_text("utf-8", "replace"))):
            assert process.poll() is None and time.monotonic() < end, log.read_text("utf-8", "replace")
            time.sleep(0.1)
        yield SimpleNamespace(port=int(found[1]), log=log)
    finally:
        platform_support.terminate_tree(process, 15)


def test_the_real_server_answers_this_account(studio):
    link = http.client.HTTPConnection("127.0.0.1", studio.port, timeout=60)
    for path, status in (("/api/status", 200), ("/api/agent/states", 200)):  # the second is closed if the system does not say it
        link.request("GET", path)
        answer = link.getresponse()
        assert (answer.status, bool(answer.read())) == (status, True)
    link.close()
    assert "cannot see whose program" not in studio.log.read_text("utf-8", "replace")


def test_the_real_server_refuses_another_account(studio):
    other = somebody_else()
    for path in ("/", "/api/status", "/media/x.png", "/v1/models"):
        for method in ("GET", "POST"):
            done = subprocess.run([*other, "curl", "-s", "--noproxy", "localhost", "-m", "60", "-X", method, "-w", "%{http_code}",
                                   f"http://localhost:{studio.port}{path}"], capture_output=True, text=True, timeout=90)
            assert done.stdout.endswith("403") and "Another account of this computer" in done.stdout, (path, done)
