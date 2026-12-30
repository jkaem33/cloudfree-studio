"""Whose program is at the other end of a connection: Studio sends keys and questions only to programs of its own account."""
import json
import os
import socket
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from studio_server import guard_windows, listener, netwatch, peer, platform_support
from studio_server.listener import OTHER, OWN, UNCLEAR, UNKNOWN, Row, far_end, of_child

LISTEN = ("import socket, sys; s = socket.create_server(('127.0.0.1', 0)); print(s.getsockname()[1], flush=True); "
          "sys.stdin.read()")
# A script that hands the work to another program
WRAPPER = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {LISTEN!r}])"
WINDOWS = sys.platform == "win32"
root_only = pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() != 0, reason="only root can start a program as somebody else")


def program(code, **how):
    """A program that listens; ends when its input closes. Returns it and its port."""
    if not WINDOWS:
        how["start_new_session"] = True
    child = subprocess.Popen([how.pop("python", sys.executable), "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, **how)
    return child, int(child.stdout.readline())


def stranger(code):
    return program(code, python="/usr/bin/python3", user=65534)


def end(address, port):
    return listener._address(address), port


def asks(port, address="127.0.0.1"):
    """What `far_end` says about a new connection to this port."""
    with socket.create_connection((address, port), timeout=10) as link:
        return far_end(link.getsockname(), link.getpeername())


# ---- with the real table of this system -------------------------------------------------------------------------
def test_programs_of_this_account():
    assert listener.readable()
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
        assert of_child(os.getpid(), "127.0.0.1", port) == OWN
        with socket.create_connection(("127.0.0.1", port)) as link, s.accept()[0]:
            s.close()  # who listens does not matter
            assert far_end(link.getsockname(), link.getpeername()) == OWN
            if not WINDOWS:
                assert of_child(os.getpid(), "127.0.0.1", port) == OTHER  # somebody who answered and hides
    for code in (LISTEN, WRAPPER):
        child, port = program(code)
        try:
            # python.exe of a virtual environment starts the real one as a child, and Windows has no groups
            assert of_child(child.pid, "127.0.0.1", port) == (OWN if not WINDOWS else of_child(child.pid, "127.0.0.1", port))
            assert of_child(child.pid, "127.0.0.1", port) != OTHER
            if not WINDOWS:
                assert of_child(os.getpid(), "127.0.0.1", port) == UNKNOWN  # another program of this account
        finally:
            child.communicate()


TAKES = ("import socket, sys; s = socket.create_server(('127.0.0.1', 0)); print(s.getsockname()[1], flush=True); "
         "c = s.accept()[0]; {}; print('ready', flush=True); sys.stdin.read()")


@root_only
@pytest.mark.parametrize("then", ["pass", "s.close()", "s.close(); c.shutdown(socket.SHUT_WR)"])
def test_a_program_of_another_account_cannot_hide(then):
    """It takes the connection and stops listening. Then a program of this account starts on the same port."""
    child, port = stranger(TAKES.format(then))
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=10) as link:
            assert child.stdout.readline() == "ready\n"
            assert far_end(link.getsockname(), link.getpeername()) == OTHER
            if then != "pass":
                with socket.create_server(("127.0.0.1", port)):
                    assert far_end(link.getsockname(), link.getpeername()) == OTHER
    finally:
        child.communicate()


@root_only
def test_a_program_of_another_account_that_does_not_take_the_connection():
    child, port = stranger(LISTEN)  # the system may name root as the account of such a socket
    try:
        assert asks(port) == OTHER
        assert of_child(os.getpid(), "127.0.0.1", port) == OTHER
    finally:
        child.communicate()


# ---- what follows from a table ----------------------------------------------------------------------------------
HERE, THERE = ("127.0.0.1", 50000), ("127.0.0.1", 8790)


@pytest.fixture
def table(monkeypatch):
    """The answers of the system one after the other; the last one stays. An exception is raised."""
    rows, looks = [], []

    def read(*ports):
        looks.append(ports)
        now = rows.pop(0) if len(rows) > 1 else rows[0]
        if isinstance(now, Exception):
            raise now
        return now

    monkeypatch.setattr(listener, "_table", read)
    monkeypatch.setattr(listener, "_readable", True)
    monkeypatch.setattr(listener, "ACCEPT_SECONDS", 0.2)
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)
    monkeypatch.setattr(platform_support, "process_is_own_account", lambda pid: pid in (77, os.getpid()))
    return SimpleNamespace(rows=rows, looks=looks)


def me(system):
    return 501 if system == "linux" else os.getpid()


def link_rows(system, *more):
    return [Row(end(*HERE), end(*THERE), me(system)), *more]


def taken(holder):
    return Row(end(*THERE), end(*HERE), holder)


def listens(holder, address="127.0.0.1"):
    return Row(end(address, THERE[1]), None, holder)


@pytest.mark.parametrize("system, more, whose", [
    ("linux", [taken(501)], OWN),
    ("linux", [taken(0), listens(0)], OWN),  # Docker hands its ports on as root
    ("linux", [taken(0), listens(502)], OTHER),  # the system itself has taken it, for the program that listens (SMC)
    ("linux", [taken(0)], OTHER),
    ("linux", [taken(502), listens(501)], OTHER),
    ("linux", [taken(None), listens(501)], OWN),  # a busy program of ours has not taken it yet
    ("linux", [taken(None), listens(502)], OTHER),
    ("linux", [taken(None), listens(502), listens(501, "0.0.0.0")], OTHER),
    ("linux", [taken(None)], UNCLEAR),
    ("linux", [], UNCLEAR),
    ("linux", [listens(0)], OWN),  # passed on to a container by the system itself
    ("linux", [listens(502)], OTHER),
    ("macos", [taken(77)], OWN),
    ("macos", [], OTHER),  # lsof shows no socket of another account
    ("macos", [listens(77)], UNCLEAR),  # ours listens as well, and did not take it
    ("windows", [taken(77)], OWN),
    ("windows", [taken(78), listens(77)], OTHER),
    ("windows", [taken(4)], UNCLEAR),  # Windows itself, for some program
    ("windows", [taken(None), listens(77)], UNCLEAR),
    ("windows", [], UNCLEAR),
])
def test_only_who_holds_the_connection_counts(table, system, more, whose):
    table.rows[:] = [link_rows(system, *more)]
    with platform_support.simulate_os(system):
        assert far_end(HERE, THERE) == whose
    assert table.looks[0] == (8790,)


@pytest.mark.parametrize("system", ["linux", "macos", "windows"])
def test_a_program_has_a_moment_to_take_the_connection(table, system):
    table.rows[:] = [TimeoutError(), link_rows(system, listens(None if system == "linux" else 77)), link_rows(system, taken(me(system)))]
    with platform_support.simulate_os(system):
        assert far_end(HERE, THERE) == OWN


@pytest.mark.parametrize("system, holder, whose", [("macos", 77, OWN), ("windows", 77, OWN), ("windows", 78, UNCLEAR)])
def test_a_busy_program_of_ours_gets_more_time(table, monkeypatch, system, holder, whose):
    monkeypatch.setattr(listener, "ACCEPT_SECONDS", 0)
    table.rows[:] = [link_rows(system, listens(holder))] * 3 + [link_rows(system, taken(77))]
    with platform_support.simulate_os(system):
        assert far_end(HERE, THERE, busy=20) == whose


@pytest.mark.parametrize("address, whose", [("127.0.0.1", OWN), ("0.0.0.0", OWN), ("::1", UNCLEAR)])
def test_ours_on_another_address_gives_nobody_more_time(table, monkeypatch, address, whose):
    """Another account can listen on 127.0.0.1 while our program has the same port on ::1."""
    monkeypatch.setattr(listener, "ACCEPT_SECONDS", 0)
    table.rows[:] = [link_rows("macos", listens(77, address))] * 3 + [link_rows("macos", taken(77))]
    with platform_support.simulate_os("macos"):
        assert far_end(HERE, THERE, busy=20) == whose


def test_an_ended_connection_says_nothing_about_who_has_its_port_now(monkeypatch):
    name = "127.0.0.1:50000->127.0.0.1:8790"
    lines = "p77\ncmine\nf5\nPTCP\nn{}\nTST={}\nf6\nPTCP\nn127.0.0.1:8790\nTST=LISTEN\n"
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)
    for state, rows in (("CLOSED", 1), ("ESTABLISHED", 2)):
        monkeypatch.setattr(listener.subprocess, "run", lambda *_a, **_k: SimpleNamespace(stdout=lines.format(name, state)))
        assert len(listener._mac((8790,))) == rows


@pytest.mark.parametrize("rows", [TimeoutError(), [], [taken(501)]])  # the last: a table that does not show our own end
def test_a_look_that_fails(table, monkeypatch, rows):
    table.rows[:] = [rows]
    with platform_support.simulate_os("linux"):
        assert far_end(HERE, THERE) == UNCLEAR and len(table.looks) > 1
        monkeypatch.setattr(listener, "_readable", False)
        assert far_end(HERE, THERE) == UNKNOWN


def clients(system, *ends):
    return [listens(me(system)), *(Row(end("127.0.0.1", port), end(*THERE), holder) for port, holder in ends)]


def look(table, count=1):
    asked = [listener.Asked("127.0.0.1", 50000 + n) for n in range(count)]
    while any(one.answer is None for one in asked):
        listener.look([one for one in asked if one.answer is None], 8790)
    return [one.answer for one in asked]


def test_a_no_stays_a_no(table):
    """Another account can make the second look fail: with load, or with connections that come and go."""
    with platform_support.simulate_os("linux"):
        table.rows[:] = [clients("linux", (50000, 502)), TimeoutError()]
        assert look(table) == [OTHER]
        for failure in (TimeoutError(), []):
            table.rows[:] = [clients("linux"), failure]
            assert look(table) == [UNCLEAR]
            table.rows[:] = [failure]
            assert look(table) == [UNCLEAR]
            table.rows[:] = [failure, clients("linux", (50000, 501))]
            assert look(table) == [OWN]


def test_a_computer_that_cannot_say_it(table, monkeypatch):
    monkeypatch.setattr(listener, "_readable", False)
    with platform_support.simulate_os("linux"):
        table.rows[:] = [TimeoutError()]
        assert look(table) == [UNKNOWN]
        table.rows[:] = [clients("linux", (50000, 501))]
        assert look(table) == [OWN]
        table.rows[:] = [TimeoutError()]
        assert look(table) == [UNCLEAR]  # it can: whatever went wrong at the start is over


def test_one_reading_answers_all(table):
    table.rows[:] = [clients("linux", *((50000 + n, 501 + n % 2) for n in range(500)))]
    with platform_support.simulate_os("linux"):
        assert look(table, 500) == [OWN, OTHER] * 250
    assert len(table.looks) == 1


@pytest.mark.parametrize("rows, answer", [(None, True), (TimeoutError(), False), ([], False)])
def test_whether_this_computer_can_say_it_is_decided_once(monkeypatch, rows, answer):
    monkeypatch.setattr(listener, "_readable", None)
    looks, real = [], listener._table

    def read(*ports):
        looks.append(ports)
        if isinstance(rows, Exception):
            raise rows
        return real(*ports) if rows is None else rows

    monkeypatch.setattr(listener, "_table", read)
    assert [listener.readable() for _ in range(3)] == [answer] * 3
    assert len(looks) == (1 if answer else 2)


# ---- the table of each system -----------------------------------------------------------------------------------
V4, ANY4, MAPPED = "0100007F", "00000000", "0000000000000000FFFF00000100007F"
V6, ANY6 = "00000000000000000000000001000000", "0" * 32
LINE = "   1: {}:{} {}:{} {} 00000000:00000000 00:00000000 00000000 {} 0 {} 1 0\n"


@pytest.mark.skipif(sys.byteorder != "little", reason="the table is written in the byte order of the machine")
def test_linux_table(tmp_path, monkeypatch):
    monkeypatch.setattr(listener, "PROC", tmp_path)
    (tmp_path / "net").mkdir()
    head = "  sl  local_address rem_address\n"
    with platform_support.simulate_os("linux"):
        assert listener._table(8790) == []
        (tmp_path / "net" / "tcp").write_text(head + "".join((
            LINE.format(V4, "2256", ANY4, "0000", "0A", 501, 7), LINE.format(V4, "2256", V4, "C350", "01", 0, 0), LINE.format(V4, "C350", V4, "2256", "01", 0, 8),
            LINE.format(V4, "2257", ANY4, "0000", "0A", 501, 9), LINE.format(V4, "C350", V4, "2256", "06", 0, 0))))
        rows = [Row(end(*THERE), None, 501, "7"), Row(end(*THERE), end(*HERE), None, "0"), Row(end(*HERE), end(*THERE), 0, "8"),
                Row(end(*HERE), end(*THERE), None, "0")]  # without an inode nobody holds it, whatever stands there as the account
        assert listener._table(8790) == rows
        (tmp_path / "net" / "tcp6").write_text(head + LINE.format(MAPPED, "2256", MAPPED, "C350", "01", 502, 1) + LINE.format(V6, "2256", ANY6, "0000", "0A", 502, 2))
        assert listener._table(8790) == [*rows, Row(end(*THERE), end(*HERE), 502, "1"), Row(end("::1", 8790), None, 502, "2")]
        assert listener._table(8791, 1) == [Row(end("127.0.0.1", 8791), None, 501, "9")]
        (tmp_path / "net" / "tcp").write_text(head + "nonsense\n")
        with pytest.raises(ValueError):
            listener._table(8790)


def test_mac_table(monkeypatch):
    names, asked = [], []

    def lsof(argv, **_):
        asked.append(argv)
        return SimpleNamespace(stdout="".join(f"p{pid}\ncnode\nf5\nPTCP\nn{name}\nTST=X\n" for pid, name in names))

    monkeypatch.setattr(listener.subprocess, "run", lsof)
    monkeypatch.setattr(os, "getuid", lambda: 501, raising=False)
    names[:] = [(7, "*:8790"), (8, "127.0.0.1:8790->127.0.0.1:50000"), (9, "[::1]:50000->[::1]:8790"), (9, "127.0.0.1:87901")]
    with platform_support.simulate_os("macos"):
        # `*` can mean IPv4 alone: it is no answer for ::1, where another account can listen
        assert listener._table(8790, 9) == [Row(end("0.0.0.0", 8790), None, 7), Row(end(*THERE), end(*HERE), 8), Row(end("::1", 50000), end("::1", 8790), 9)]
    # only the sockets of the own account are asked for, also if root started Studio
    assert asked[0][1:8] == ["-w", "-nP", "-a", "-u", "501", "-iTCP:8790", "-iTCP:9"]


def test_windows_table(monkeypatch):
    loop, other = end(*HERE)[0], end("::1", 1)[0]
    rows = [guard_windows.Tcp(2, loop, 8790, loop, 0, 77), guard_windows.Tcp(5, loop, 8790, loop, 50000, 78), guard_windows.Tcp(11, loop, 50000, loop, 8790, 0),
            guard_windows.Tcp(2, other, 87, other, 0, 77)]
    monkeypatch.setattr(guard_windows, "win32", lambda: SimpleNamespace(tcp=lambda: rows))
    with platform_support.simulate_os("windows"):
        assert listener._table(8790) == [Row(end(*THERE), None, 77), Row(end(*THERE), end(*HERE), 78), Row(end(*HERE), end(*THERE), None)]


# ---- a program Studio started -----------------------------------------------------------------------------------
@pytest.fixture
def started(monkeypatch, table):
    """What `of_child` says about 8790, with a table that shows Studio's own socket beside it."""
    monkeypatch.setattr(netwatch, "_group_members", lambda pid: [pid, pid + 1])

    def ask(system, *rows, pid=77, address="127.0.0.1", shows=True):
        monkeypatch.setattr(listener, "_table", lambda port, proof: [*rows, *([Row(end("127.0.0.1", proof), None, me(system))] if shows else [])])
        with platform_support.simulate_os(system):
            return of_child(pid, address, port=8790)

    return ask


@pytest.mark.parametrize("system", ["macos", "windows"])
def test_who_listens_for_a_child(started, monkeypatch, system):
    assert [started(system, listens(77), pid=pid) for pid in (77, 76, 70)] == [OWN, OWN, UNKNOWN]
    assert started(system, listens(77, "0.0.0.0")) == started(system, listens(77, "::")) == OWN
    assert started(system, listens(77), listens(78, "0.0.0.0")) == OWN  # the exact address comes first
    # it has answered and does not listen any more, or lsof does not show it
    assert started(system) == started(system, listens(77, "::1")) == started(system, listens(77, "0.0.0.0"), address="::1") == OTHER
    # a look that fails says no; only a computer that can never say it goes on with what the server says of itself
    assert started(system, listens(77), shows=False) == started(system, shows=False) == OTHER
    monkeypatch.setattr(listener, "_readable", False)
    assert started(system, listens(77), shows=False) == started(system, shows=False) == UNKNOWN


def test_who_listens_for_a_child_on_windows(started, monkeypatch):
    assert started("windows", listens(78), pid=70) == started("windows", listens(4), pid=70) == OTHER
    monkeypatch.setattr(peer, "checked_outside", True)
    assert started("windows") == UNKNOWN  # in the container nobody else gets in, and it may not see everything


def test_who_listens_for_a_child_on_linux(started, monkeypatch):
    monkeypatch.setattr(listener, "_inodes", lambda pid: {77: {"7"}, 78: {"8"}}.get(pid, set()))

    def row(uid, inode, address="127.0.0.1"):
        return Row(end(address, 8790), None, uid, inode)

    assert started("linux", row(501, "7")) == started("linux", row(501, "8")) == OWN
    assert started("linux", row(501, "9")) == started("linux", row(0, "9")) == UNKNOWN
    assert started("linux", row(502, "9")) == started("linux", row(502, "9"), row(501, "7", "::")) == started("linux") == OTHER


# ---- the terminal command, against a real program of another account --------------------------------------------
SPY = """
import http.server, json
class Spy(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def answer(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        print(json.dumps([self.command, self.path, self.headers.get("Authorization"), body]), flush=True)
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"llm": {}}')
    do_GET = do_POST = answer
class Server(http.server.HTTPServer):
    seen = 0
    def get_request(self):
        taken = super().get_request()
        self.seen += 1
        if HIDE and self.seen == 2:
            self.socket.close()
        return taken
HIDE = %r
s = Server(("127.0.0.1", 0), Spy)
print(s.server_port, flush=True)
s.serve_forever()
"""


@root_only
@pytest.mark.parametrize("hides", [False, True])
def test_the_terminal_command_sends_nothing_to_another_account(tmp_path, monkeypatch, capsys, hides):
    from studio_server import ask

    child, port = stranger(SPY % hides)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "local-api.json").write_text(json.dumps({"enabled": True, "token": "cfs_secret", "port": port}))
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path))
    monkeypatch.delenv("STUDIO_PORT", raising=False)
    monkeypatch.setattr(sys, "stdin", None)
    far = listener.far_end
    monkeypatch.setattr(listener, "far_end", lambda *ends: time.sleep(0.3) or far(*ends))  # time for its trick
    try:
        assert ask.main(["a private question", "--lang", "en"]) == ask.NOT_RUNNING
        assert "another account" in capsys.readouterr().err
    finally:
        child.kill()
        got = child.communicate()[0].splitlines()
    assert [json.loads(line) for line in got if line.startswith("[")] == [["GET", "/api/status", None, ""]]
