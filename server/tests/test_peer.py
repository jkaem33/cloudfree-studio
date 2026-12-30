"""Whose program is at the other end: only this account may connect programs."""
import os
import socket
import subprocess
import sys
from types import SimpleNamespace

import pytest

from studio_server import peer, platform_support
from studio_server.peer import same_account

CLIENT = "import socket, sys; s = socket.create_connection(('127.0.0.1', int(sys.argv[1]))); sys.stdin.read()"


@pytest.fixture
def server():
    with socket.create_server(("127.0.0.1", 0)) as s:
        yield s, s.getsockname()[1]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX")
def test_a_program_of_this_account(server):
    s, port = server
    child = subprocess.Popen([sys.executable, "-c", CLIENT, str(port)], stdin=subprocess.PIPE)
    try:
        _, client = s.accept()
        assert same_account(*client, port)
        assert not same_account(client[0], client[1], port + 1)
        assert not same_account("127.0.0.2", client[1], port)
    finally:
        child.communicate()
    assert not same_account(*client, port)  # it has hung up


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() != 0, reason="only root can start a program as somebody else")
def test_a_program_of_another_account(server):
    s, port = server
    child = subprocess.Popen(["/usr/bin/env", "python3", "-c", CLIENT, str(port)], stdin=subprocess.PIPE, user=65534)
    try:
        _, client = s.accept()
        assert not same_account(*client, port)
    finally:
        child.communicate()


@pytest.mark.parametrize("host", ["testclient", "", "192.168.0.4"])
def test_only_this_computer(host):
    assert not same_account(host, 50000, 8790)


def test_linux_table(tmp_path, monkeypatch):
    monkeypatch.setattr(peer, "PROC", tmp_path)
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)
    row = "   1: {}:C350 {}:2256 {} 00000000:00000000 00:00000000 00000000 {} 0 1 1 0\n"
    v4, mapped, v6 = "0100007F", "0000000000000000FFFF00000100007F", "00000000000000000000000001000000"

    def table(*rows, name="tcp"):
        (tmp_path / name).write_text("  sl  local_address rem_address\n" + "".join(row.format(*r) for r in rows))

    with platform_support.simulate_os("linux"):
        table((v4, v4, "01", 501))
        assert same_account("127.0.0.1", 50000, 8790)
        table((v4, v4, "01", 502))
        assert not same_account("127.0.0.1", 50000, 8790)
        # left at once: such a socket says uid 0
        table((v4, v4, "06", 0))
        assert not same_account("127.0.0.1", 50000, 8790)
        table((mapped, mapped, "01", 501), name="tcp6")
        assert same_account("127.0.0.1", 50000, 8790)
        # the same port on another loopback address is somebody else
        table((v4, v4, "01", 501), (v6, v6, "01", 502), name="tcp6")
        assert not same_account("::1", 50000, 8790)


def test_mac_and_windows(monkeypatch):
    out = {}
    monkeypatch.setattr(peer.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=out["now"]))
    with platform_support.simulate_os("macos"):
        ours = f"p{os.getpid()}\ncpython\nf9\nPTCP\nn127.0.0.1:8790->127.0.0.1:50000\n"
        out["now"] = ours + "p77\ncWebKit\nf5\nPTCP\nn127.0.0.1:50000->127.0.0.1:8790\nTST=ESTABLISHED\n"
        assert same_account("127.0.0.1", 50000, 8790)
        assert not same_account("::1", 50000, 8790)
        out["now"] = ours  # lsof shows no socket of another account
        assert not same_account("127.0.0.1", 50000, 8790)
    with platform_support.simulate_os("windows"):
        monkeypatch.setattr(platform_support, "_winapi", lambda: SimpleNamespace(process_start=lambda pid: "1" if pid == 77 else ""))
        line = "  TCP    127.0.0.1:50000    127.0.0.1:8790    HERGESTELLT    {}\r\n"
        out["now"] = line.format(77).encode()
        assert same_account("127.0.0.1", 50000, 8790)
        out["now"] = line.format(78).encode()  # another account's process cannot be opened
        assert not same_account("127.0.0.1", 50000, 8790)


def test_connecting_programs_needs_it(client, monkeypatch):
    client.headers["X-Cloudfree-Lang"] = "en"
    refused = client.patch("/api/connections", json={"enabled": True})
    assert refused.status_code == 403 and "your account" in refused.json()["detail"]
    chat = client.post("/api/chats").json()["id"]
    for method, path, body in (("POST", "/api/connections/servers", {"name": "x", "command": "x"}), ("POST", "/api/connections/import", {"text": "{}"}),
                               ("POST", "/api/connections/servers/x/start", None), ("PUT", f"/api/chats/{chat}/connections", {"servers": []}),
                               ("POST", f"/api/chats/{chat}/calls/x", {"allow": True})):
        assert client.request(method, path, json=body).status_code == 403, path
    assert client.get("/api/connections").json()["enabled"] is False
