"""A connected program that runs already (mcp_client.Http): whose program gets the key and the calls."""
import asyncio
import os
import socket
import subprocess
import sys

import pytest

import fake_mcp_server
from studio_server import i18n, listener
from studio_server.mcp_client import Http, McpError, Session

KEY = {"X-Key": "k1"}


@pytest.fixture(autouse=True)
def english():
    with i18n.use_lang("en"):
        yield


@pytest.fixture
def web():
    fake_mcp_server.Handler.seen.clear()
    server = fake_mcp_server.http()
    yield server, fake_mcp_server.Handler.seen
    server.shutdown()
    server.server_close()


@pytest.fixture
def whose(monkeypatch):
    """What the system says about an address; own if nothing is set."""
    said = {}
    monkeypatch.setattr(listener, "far_end", lambda here, there, busy=0: said.get(there[0], said.get("*", listener.OWN)))
    return said


async def tools(url, headers=KEY):
    session = Session(Http(url, headers), "1")
    try:
        return len(await session.open())
    finally:
        await session.close()


def test_the_real_look_finds_our_own_server(web):
    server, seen = web
    assert asyncio.run(tools(f"http://127.0.0.1:{server.server_port}/mcp")) == 6
    assert seen[-1] == {"deleted": "s1"} and seen[0]["Host"] == f"127.0.0.1:{server.server_port}"


@pytest.mark.parametrize("path", ["/mcp", "/mcp?access_token=sehrgeheim1"])
def test_nothing_goes_to_another_account(web, whose, path):
    server, seen = web
    whose["*"] = listener.OTHER
    for headers in (KEY, {}):
        with pytest.raises(McpError, match="another account") as error:
            asyncio.run(tools(f"http://127.0.0.1:{server.server_port}{path}", headers))
        assert "sehrgeheim1" not in str(error.value)
    assert seen == []


def test_nothing_goes_out_if_the_look_fails(web, whose):
    """Another account can bring that about, so it does not matter whether the connection holds a key."""
    server, seen = web
    whose["*"] = listener.UNCLEAR
    for host in ("127.0.0.1", "localhost"):
        for headers in (KEY, {}):
            with pytest.raises(McpError, match="cannot see which account"):
                asyncio.run(tools(f"http://{host}:{server.server_port}/mcp", headers))
    assert seen == []


@pytest.mark.parametrize("trick", ["s.close()", "pass"])
def test_a_real_program_of_another_account(trick):
    """It takes the connection and stops listening at once, so that nobody can say who listened."""
    if not hasattr(os, "getuid") or os.getuid() != 0:
        pytest.skip("only root can start a program as somebody else")
    code = (f"import socket, sys; s = socket.create_server(('127.0.0.1', 0)); print(s.getsockname()[1], flush=True); c = s.accept()[0]; {trick}; "
            "c.settimeout(30); print(c.recv(1000), flush=True)")
    child = subprocess.Popen(["/usr/bin/python3", "-c", code], stdout=subprocess.PIPE, text=True, user=65534)
    try:
        port = int(child.stdout.readline())
        with pytest.raises(McpError, match="another account"):
            asyncio.run(tools(f"http://127.0.0.1:{port}/mcp", {}))
        assert child.communicate(timeout=30)[0] == "b''\n"
    finally:
        child.kill()


def test_an_unknown_account_gets_no_key(web, whose):
    server, seen = web
    url = f"http://127.0.0.1:{server.server_port}"
    whose["*"] = listener.UNKNOWN
    for path, headers in (("/mcp", KEY), ("/mcp?key=1", {}), ("/s/4f0c9b1d2e3a4f5b6c7d/mcp", {}), ("/s/4f0c9b1d/mcp", {}), ("/s/onlylettersinthiskey/mcp", {})):
        with pytest.raises(McpError, match="cannot see which account"):
            asyncio.run(tools(url + path, headers))
    assert seen == []
    # nothing to protect, on a computer that cannot say it of any program
    with pytest.raises(McpError, match="401"):
        asyncio.run(tools(url + "/mcp", {}))
    assert len(seen) == 1


def test_every_new_connection_is_looked_at(web, whose):
    """The server ends, and somebody else takes its port while Studio thinks it is connected."""
    server, seen = web

    async def go():
        session = Session(Http(f"http://127.0.0.1:{server.server_port}/mcp", KEY), "1")
        await session.open()
        before = len(seen)
        whose["*"] = listener.OTHER
        with pytest.raises(McpError, match="another account"):
            await session.call("echo", {"text": "private"}, 10)
        await session.close()
        return before

    assert asyncio.run(go()) == len(seen)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="only Linux has 127.0.0.2 without a setting")
@pytest.mark.parametrize("order", [["127.0.0.2", "127.0.0.1"], ["127.0.0.1", "127.0.0.2"]])
def test_localhost_with_somebody_else_on_the_other_address(web, whose, monkeypatch, order):
    server, seen = web
    whose["127.0.0.2"] = listener.OTHER
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *more, **kw: [
        found for one in (order if host in ("localhost", b"localhost") else [host]) for found in real(one, port, *more, **kw)])
    with socket.create_server(("127.0.0.2", server.server_port)) as other:
        assert asyncio.run(tools(f"http://localhost:{server.server_port}/mcp")) == 6
        other.settimeout(.2)
        with pytest.raises(TimeoutError):  # at most a connection that ended without a word
            while True:
                assert other.accept()[0].recv(100) == b""
    # the server still reads the name: some answer only to the one they know
    assert {s["Host"] for s in seen if "Host" in s} == {f"localhost:{server.server_port}"}


def test_localhost_as_it_is_here(web):
    server, seen = web
    assert asyncio.run(tools(f"http://localhost:{server.server_port}/mcp")) == 6
    server.shutdown()
    server.server_close()
    with pytest.raises(McpError, match="Nothing answers at http://localhost:"):
        asyncio.run(tools(f"http://localhost:{server.server_port}/mcp?access_token=sehrgeheim1"))
