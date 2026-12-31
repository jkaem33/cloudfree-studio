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
import typing
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from studio_server import connections, i18n, listener, peer, platform_support, security
from studio_server.listener import OTHER, OWN, UNCLEAR, UNKNOWN
from studio_server.peer import account, same_account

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
        assert account(*client, port + 1) == UNCLEAR and not same_account(*client, port + 1)  # nobody of us listens there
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


def test_the_warning_when_this_computer_cannot_say_it(monkeypatch, caplog):
    for answer, rows in ((True, 0), (False, 1)):
        monkeypatch.setattr(listener, "readable", lambda answer=answer: answer)
        peer._begin()
        assert len([r for r in caplog.records if r.name == "studio.peer"]) == rows


# ---- one look for each connection --------------------------------------------------------------------------------
def connection(port, desk):
    return peer.Connection(("127.0.0.1", port), ("127.0.0.1", 8790), desk)


@pytest.fixture
def looks(monkeypatch):
    """Which ports each reading of the table was for. `answers` by port; a port that is not in it is left out."""
    found = SimpleNamespace(groups=[], answers={}, wait=0.05)

    def look(asked, server_port):
        assert server_port == 8790
        found.groups.append([one.end[1] for one in asked])
        time.sleep(found.wait)
        for one in asked:
            one.answer = found.answers.get(one.end[1])

    monkeypatch.setattr(listener, "look", look)
    return found


def test_requests_of_a_connection_share_one_look(looks):
    looks.answers[50000] = OWN

    async def run():
        link = connection(50000, peer.Desk())
        first, *others = [asyncio.create_task(link.account()) for _ in range(5)]
        await asyncio.sleep(0.01)
        first.cancel()  # its client left; the others still wait for the same answer
        assert await asyncio.gather(*others) == [OWN] * 4 and await link.account() == OWN

    asyncio.run(run())
    assert looks.groups == [[50000]]


def test_many_connections_do_not_make_the_person_wait(looks):
    """Another account opens a thousand connections. One reading answers all that wait, and the next one is for who came meanwhile."""
    foreign = range(20000, 21000)
    looks.answers.update({50000: OWN, 50001: OWN})

    async def run():
        desk = peer.Desk()
        many = [connection(port, desk) for port in foreign]
        await asyncio.sleep(0.02)
        mine = connection(50000, desk)
        gone = connection(30000, desk)
        gone.ended()  # it does not wait any more, so nobody looks
        assert await mine.account() == OWN and await gone.account() == OTHER
        assert 50000 in looks.groups[1] and not any(30000 in group for group in looks.groups)
        looks.answers.update(dict.fromkeys(foreign, OTHER))
        assert {await link.account() for link in many} == {OTHER}
        assert await connection(50001, desk).account() == OWN  # the desk opens again

    asyncio.run(run())


def test_the_look_does_not_wait_for_the_first_request(looks):
    """Who chooses the moment could hand the connection on before, and end."""
    async def run():
        connection(50000, peer.Desk())
        await asyncio.sleep(0.05)
        assert looks.groups[0] == [50000]
        looks.answers[50000] = OWN
        await asyncio.sleep(0.2)

    asyncio.run(run())


def test_a_new_connection_is_a_new_question(monkeypatch):
    """The same port may belong to another program a moment later. Through the real HTTP server."""
    import uvicorn

    answers, looks = [OWN, OTHER, UNCLEAR], []
    says = {"page": "page", **{i18n.msg(f"security.{key}", lang): key for key in ("other_account", "account_unclear") for lang in ("en", "de")}}

    def look(asked, server_port):
        for one in asked:
            looks.append((one.end[1], server_port))
            one.answer = answers[len(looks) - 1]

    monkeypatch.setattr(listener, "look", look)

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
            links, seen = [http.client.HTTPConnection("localhost", port, timeout=20) for _ in range(3)], []
            for n in (0, 0, 1, 0, 2):
                link = links[n]
                if link.sock is None:
                    link.sock = socket.create_connection(("127.0.0.1", port), timeout=20)
                link.request("GET", "/")
                answer = link.getresponse()
                seen.append((answer.status, says.get(answer.read().decode()), answer.headers["connection"]))
            page = (200, "page", None)
            assert seen == [page, page, (403, "other_account", "close"), page, (403, "account_unclear", "close")]
            assert len(looks) == 3 and {server for _, server in looks} == {port} and len(set(looks)) == 3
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
          ("GET", "/api/agent/runs/x/changes/x"), ("GET", "/api/wissen/durchsuchen"), ("POST", "/api/wissen/ordner"), ("POST", "/api/wissen/ordner/x/ort"),
          ("GET", "/api/sources/search"), ("POST", "/api/sources/files"), ("POST", "/api/workspace/schedules"),
          ("POST", "/api/workspace/schedules/x/run"), ("PUT", "/api/workspace/schedules/x"), ("GET", "/api/workspace/schedules/files?folder=x"),
          ("GET", "/api/local-api/token"), ("POST", "/api/local-api/token"),
          ("PATCH", "/api/connections"), ("POST", "/api/connections/servers"), ("POST", "/api/connections/servers/x/start"),
          ("PUT", "/api/chats/x/connections"), ("POST", "/api/chats/x/calls/x"), ("GET", "/api/connections"),
          ("POST", "/api/wissen/suche"), ("POST", "/api/update/apply"), ("GET", "/api/backup/folders"), ("POST", "/api/backup/create"),
          ("POST", "/api/backup/auto"), ("POST", "/api/backup/verify"), ("POST", "/api/backup/restore")]


def test_a_system_that_does_not_say_it_locks_nobody_out(ask, client):
    unknown = ask(UNKNOWN)
    for path in ("/api/status", "/api/chats", "/api/agent", "/api/wissen", "/api/local-api", "/api/backup", "/api/update", "/api/workspace/schedules"):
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


# What stays open when this computer cannot say whose program asks. Whole groups work only with what is in Studio's folder
OPEN = """bookmarks chat-import chatbilder chats diagnose diktat dokumente einstellungen events export figuren grundanweisung hardware images
    jobs llm manners models nachtschicht notizen pack papierkorb personas presets preview projekte prompt-helper self-check sicherheit skills
    speicher status storyboards usage videos vorlagen warteschlange workspace/adapter workspace/audio workspace/document workspace/earlier-layers workspace/films workspace/layers
    workspace/picture workspace/render workspace/state workspace/step workspace/transform workspace/vision""".split()
# and in the groups that have closed routes, these. `app`: only for the desktop app, with a token of its own or as a wish it decides on
OPEN_ROUTES = {
    ("GET", "/api/agent"), ("GET", "/api/backup"), ("GET", "/api/wissen"), ("DELETE", "/api/wissen/ordner/x"), ("POST", "/api/wissen/neu-indizieren"),
    ("GET", "/api/local-api"), ("PATCH", "/api/local-api"), ("GET", "/api/update"), ("POST", "/api/update/check"), ("POST", "/api/update/later"),
    ("POST", "/api/update/restart"),
    ("GET", "/api/workspace/schedules"), ("GET", "/api/app/pending"), ("POST", "/api/app/mode"), ("POST", "/api/app/shutdown")}
# A field with such a name leads out of Studio's folder. A project holds only the ids of shared folders; the chat looks itself
LEADS_OUT = {"path", "pfad", "folder", "folders", "command", "url"}
CHECKED = {("POST", "/api/projekte"), ("PATCH", "/api/projekte/x"), ("POST", "/api/chats/x/messages")}


def fields(kind, seen):
    """The names of all fields of a body, also of the models inside it."""
    if isinstance(kind, type) and issubclass(kind, BaseModel) and kind not in seen:
        seen.add(kind)
        for name, field in kind.model_fields.items():
            yield name
            yield from fields(field.annotation, seen)
    for inner in typing.get_args(kind):
        yield from fields(inner, seen)


def test_every_route_is_decided_on(client):
    """A new route fails here until somebody has decided: does it read or change files outside Studio's folder, hand out a secret or
    start a program? Then it belongs into `security.PROVEN_ONLY`, else into the lists above."""
    for route in client.app.routes:
        path = re.sub(r"\{\w+(:path)?\}", "x", route.path)
        dependant = getattr(route, "dependant", None)
        names = {p.name for p in (*dependant.query_params, *dependant.path_params)} if dependant else set()
        for body in dependant.body_params if dependant else ():
            names |= {body.name, *fields(body.field_info.annotation, set())}
        for method in route.methods or ():
            one = (method, path)
            if security.proven_only(*one) or any(d.dependency is connections._own_account for d in getattr(route, "dependencies", ())):
                assert one not in OPEN_ROUTES, one
                continue
            assert not path.startswith("/api/") or one in OPEN_ROUTES or any(f"{path}/".startswith(f"/api/{group}/") for group in OPEN), one
            assert not names & LEADS_OUT or one in CHECKED, (one, names & LEADS_OUT)


def test_a_chat_does_not_search_the_folders_for_somebody_unknown(ask, client):
    unknown, own = ask(UNKNOWN), ask(OWN)
    chat = own.post("/api/chats", json={}).json()["id"]
    messages = f"/api/chats/{chat}/messages"
    for more in ({"wissen": True}, {"research": True}):
        answer = unknown.post(messages, json={"content": "What is in my contract?", **more}, headers={"X-Cloudfree-Lang": "en"})
        assert answer.status_code == 403 and "your account" in answer.json()["detail"]
    assert own.get(f"/api/chats/{chat}").json()["messages"] == []
    assert own.post(messages, json={"content": "What is in my contract?", "wissen": True}).status_code == 200
    question = own.get(f"/api/chats/{chat}").json()["messages"][0]["id"]
    # the same question in other words searches again
    assert unknown.post(f"{messages}/{question}/edit", json={"content": "And in the other one?"}).status_code == 403
    assert own.post(f"{messages}/{question}/edit", json={"content": "And in the other one?"}).status_code == 200
    assert unknown.post(messages, json={"content": "Thank you"}).status_code == 200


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
