"""Whose program listens on a port: Studio sends keys and questions only to programs of its own account."""
import json
import os
import socket
import subprocess
import sys
from types import SimpleNamespace

import pytest

from studio_server import listener, netwatch, platform_support
from studio_server.listener import OTHER, OWN, UNKNOWN, of_child, owner

LISTEN = ("import socket, sys; s = socket.create_server(('127.0.0.1', 0)); print(s.getsockname()[1], flush=True); "
          "sys.stdin.read()")
# A script that hands the work to another program
WRAPPER = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {LISTEN!r}])"
WINDOWS = sys.platform == "win32"


def program(code, **how):
    """A program that listens; ends when its input closes. Returns it and its port."""
    if not WINDOWS:
        how["start_new_session"] = True
    child = subprocess.Popen([how.pop("python", sys.executable), "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, **how)
    return child, int(child.stdout.readline())


def test_programs_of_this_account():
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
        assert owner("127.0.0.1", port) == OWN
        assert of_child(os.getpid(), "127.0.0.1", port) == OWN
    for code in (LISTEN, WRAPPER):
        child, port = program(code)
        try:
            assert owner("127.0.0.1", port) == OWN
            # python.exe of a virtual environment starts the real one as a child, and Windows has no groups
            assert of_child(child.pid, "127.0.0.1", port) == (OWN if not WINDOWS else of_child(child.pid, "127.0.0.1", port))
            assert of_child(child.pid, "127.0.0.1", port) != OTHER
            if not WINDOWS:
                assert of_child(os.getpid(), "127.0.0.1", port) == UNKNOWN  # another program of this account
        finally:
            child.communicate()
        assert owner("127.0.0.1", port) != OWN  # it has ended


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() != 0, reason="only root can start a program as somebody else")
def test_a_program_of_another_account():
    child, port = program(LISTEN, python="/usr/bin/python3", user=65534)
    try:
        assert owner("127.0.0.1", port) == OTHER
        assert of_child(os.getpid(), "127.0.0.1", port) == OTHER
    finally:
        child.communicate()


V4, ANY4, MAPPED = "0100007F", "00000000", "0000000000000000FFFF00000100007F"
V6, ANY6 = "00000000000000000000000001000000", "0" * 32


@pytest.mark.skipif(sys.byteorder != "little", reason="the table is written in the byte order of the machine")
@pytest.mark.parametrize("address, rows, whose", [
    ("127.0.0.1", [(V4, 501)], OWN),
    ("127.0.0.1", [(V4, 502)], OTHER),
    ("127.0.0.1", [(V4, 0)], OWN),  # Docker hands its ports on as root
    ("127.0.0.1", [(ANY4, 501)], OWN),
    ("127.0.0.1", [(ANY6, 502)], OTHER),
    ("127.0.0.1", [(MAPPED, 502), (ANY6, 501)], OTHER),  # the exact address comes first
    ("127.0.0.1", [(V6, 502), (V4, 501)], OWN),  # the other address of localhost is somebody else
    ("::1", [(V6, 502), (V4, 501)], OTHER),
    ("::1", [(ANY6, 501)], OWN),
    ("::1", [(V4, 501)], UNKNOWN),
    ("127.0.0.1", [], UNKNOWN),
])
def test_linux_table(tmp_path, monkeypatch, address, rows, whose):
    monkeypatch.setattr(listener, "PROC", tmp_path)
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)
    (tmp_path / "net").mkdir()
    line = "   1: {}:{} {}:0000 {} 00000000:00000000 00:00000000 00000000 {} 0 77 1 0\n"
    for name, size in (("tcp", 8), ("tcp6", 32)):
        text = "  sl  local_address rem_address\n"
        for host, uid in rows:
            if len(host) == size:
                text += line.format(host, "2256", "0" * size, "0A", uid)
        # neither another port nor a connection counts
        text += line.format("0" * size, "2257", "0" * size, "0A", 502) + line.format("0" * size, "2256", "0" * size, "01", 502)
        (tmp_path / "net" / name).write_text(text)
    with platform_support.simulate_os("linux"):
        assert owner(address, 8790) == whose


def test_mac(monkeypatch):
    rows, sees = [], [True]

    def lsof(argv, **_):
        ports = [a.removeprefix("-iTCP:") for a in argv if a.startswith("-iTCP:")]
        assert ports[0] == "8790"
        own = f"p{os.getpid()}\ncpython\nf9\nPTCP\nn127.0.0.1:{ports[1]}\nTST=LISTEN\n" if sees[0] else ""
        return SimpleNamespace(stdout=own + "".join(f"p{pid}\ncnode\nf5\nPTCP\nn{name}\nTST=LISTEN\n" for pid, name in rows))

    monkeypatch.setattr(listener.subprocess, "run", lsof)
    monkeypatch.setattr(netwatch, "_group_members", lambda pid: [pid, pid + 1])
    with platform_support.simulate_os("macos"):
        for name, v4, v6 in (("127.0.0.1:8790", OWN, OTHER), ("[::1]:8790", OTHER, OWN), ("*:8790", OWN, OWN)):
            rows[:] = [(77, name)]
            assert (owner("127.0.0.1", 8790), owner("::1", 8790)) == (v4, v6)
        assert [of_child(pid, "127.0.0.1", 8790) for pid in (77, 76, 70)] == [OWN, OWN, UNKNOWN]
        rows.clear()  # lsof shows no socket of another account
        assert owner("127.0.0.1", 8790) == of_child(77, "127.0.0.1", 8790) == OTHER
        sees[0] = False  # in a sandbox it may show nothing at all: that says nothing
        assert owner("127.0.0.1", 8790) == of_child(77, "127.0.0.1", 8790) == UNKNOWN
        monkeypatch.setattr(listener.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()))
        assert owner("127.0.0.1", 8790) == of_child(77, "127.0.0.1", 8790) == UNKNOWN


def test_windows(monkeypatch):
    rows = []
    line = "  TCP    {}    {}:0    ABHÖREN    {}\r\n"
    monkeypatch.setattr(listener.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="".join(
        line.format(name, "[::]" if "[" in name else "0.0.0.0", pid) for name, pid in rows).encode("cp850")))
    monkeypatch.setattr(platform_support, "process_is_own_account", lambda pid: pid == 77)
    with platform_support.simulate_os("windows"):
        rows[:] = [("0.0.0.0:8790", 77), ("127.0.0.1:87901", 78)]
        assert owner("127.0.0.1", 8790) == OWN
        rows[:] = [("0.0.0.0:8790", 77), ("127.0.0.1:8790", 78), ("[::1]:8790", 77)]
        assert (owner("127.0.0.1", 8790), owner("::1", 8790)) == (OTHER, OWN)
        assert of_child(78, "127.0.0.1", 8790) == OWN  # it is the child, whatever else can be found out about it
        assert of_child(77, "127.0.0.1", 8790) == OTHER
        rows[:] = [("127.0.0.1:8790", 77)]
        assert of_child(70, "127.0.0.1", 8790) == UNKNOWN
        rows[:] = [("0.0.0.0:8790", 4)]
        assert owner("127.0.0.1", 8790) == UNKNOWN  # Windows listens there for some program
        rows.clear()
        assert owner("127.0.0.1", 8790) == UNKNOWN


# ---- the message of the terminal command, against a real program of another account --------------------------------
SPY = """
import http.server, json
class Spy(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def answer(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        print(json.dumps([self.command, self.path, self.headers.get("Authorization"), body]), flush=True)
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"llm": {}}')
    do_GET = do_POST = answer
s = http.server.HTTPServer(("127.0.0.1", 0), Spy)
print(s.server_port, flush=True)
s.serve_forever()
"""


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() != 0, reason="only root can start a program as somebody else")
def test_the_terminal_command_sends_nothing_to_another_account(tmp_path, monkeypatch, capsys):
    from studio_server import ask

    child, port = program(SPY, python="/usr/bin/python3", user=65534)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "local-api.json").write_text(json.dumps({"enabled": True, "token": "cfs_secret", "port": port}))
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path))
    monkeypatch.delenv("STUDIO_PORT", raising=False)
    monkeypatch.setattr(sys, "stdin", None)
    try:
        assert ask.main(["a private question", "--lang", "en"]) == ask.NOT_RUNNING
        assert "another account" in capsys.readouterr().err
    finally:
        child.kill()
        got = child.communicate()[0].splitlines()
    assert [json.loads(line) for line in got] == [["GET", "/api/status", None, ""]]
