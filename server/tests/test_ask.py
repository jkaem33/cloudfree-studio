"""`python -m studio_server.ask`: a question from the terminal to the running Studio."""
import http.server
import io
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from conftest import posix_only
from studio_server import ask, local_api

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "cfs_secret-token"


class Fake(http.server.BaseHTTPRequestHandler):
    """What of Studio the command talks to."""
    seen: list = []
    answer: list = []
    status = (200, {"llm": {}})

    def log_message(self, *args):
        pass

    def send(self, status, body, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

    def do_GET(self):
        self.send(*self.status)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append((dict(self.headers), body))
        status, answer = self.answer.pop(0)
        self.send(status, answer, "text/event-stream" if isinstance(answer, bytes) else "application/json")


def chunk(finish=None, **delta):
    return b"data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]}).encode() + b"\n\n"


@pytest.fixture
def studio(tmp_path, monkeypatch):
    Fake.seen, Fake.answer, Fake.status = [], [], (200, {"llm": {}})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    monkeypatch.setenv("STUDIO_HOME", str(home))
    monkeypatch.delenv("STUDIO_PORT", raising=False)
    monkeypatch.delenv("STUDIO_LAYOUT", raising=False)

    def write(**changes):
        (home / "data" / "local-api.json").write_text(json.dumps(
            {"enabled": True, "token": TOKEN, "port": server.server_port, **changes}))

    write()
    server.write, server.home = write, home
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def pipe(monkeypatch):
    def feed(data=b"", terminal=False):
        stream = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8")
        stream.isatty = lambda: terminal
        monkeypatch.setattr(sys, "stdin", stream)
    feed(terminal=True)
    return feed


def test_the_answer_is_written_as_it_comes_and_the_thoughts_apart(studio, pipe, capsys):
    pipe("Größe: 5".encode())
    Fake.answer = [(200, b": ping\n\n" + chunk(role="assistant") + chunk(reasoning_content="hm") + chunk(content="Zwei ")
                    + chunk(content="Äpfel") + chunk("stop") + b"data: [DONE]\n\n")]
    assert ask.main(["Was", "steht da?", "--think", "--system", "kurz"]) == ask.OK
    out, err = capsys.readouterr()
    assert out == "Zwei Äpfel\n" and "hm" in err and TOKEN not in out + err
    headers, body = Fake.seen[0]
    assert headers["Authorization"] == f"Bearer {TOKEN}" and headers["Host"] == f"127.0.0.1:{studio.server_port}"
    assert body == {"messages": [{"role": "system", "content": "kurz"}, {"role": "user", "content": "Was steht da?\n\nGröße: 5"}],
                    "stream": True, "reasoning": True}


def test_json_and_a_cut_answer(studio, pipe, capsys):
    Fake.answer = [(200, {"choices": [{"message": {"content": '{"a": 1}'}, "finish_reason": "stop"}]}),
                   (200, chunk(content="half") + chunk("length") + b"data: [DONE]\n\n")]
    assert ask.main(["x", "--json", "--max-tokens", "50"]) == ask.OK
    assert json.loads(capsys.readouterr().out) == {"a": 1}
    assert Fake.seen[0][1]["response_format"] == {"type": "json_object"} and Fake.seen[0][1]["max_tokens"] == 50
    assert ask.main(["x"]) == ask.CUT
    out, err = capsys.readouterr()
    assert out == "half\n" and "length limit" in err


@pytest.mark.parametrize("raw, text", [("ä".encode("utf-16"), "ä"), ("ä".encode("cp1252"), "ä"), (b"\xef\xbb\xbfa", "a")])
def test_the_pipe_may_have_other_encodings(studio, pipe, raw, text):
    pipe(raw)
    Fake.answer = [(200, chunk("stop", content="x"))]
    assert ask.main([]) == ask.OK
    assert Fake.seen[0][1]["messages"][0]["content"] == text


def test_each_problem_has_its_own_code_and_a_clear_text(studio, pipe, capsys):
    (studio.home / "data" / "settings.json").write_text(json.dumps({"language": "de"}))
    assert ask.main([]) == ask.USAGE and "Stell eine Frage" in capsys.readouterr().err
    pipe(b"a\x00b")
    assert ask.main(["x"]) == ask.USAGE and "kein Text" in capsys.readouterr().err
    pipe(terminal=True)
    studio.write(enabled=False)
    assert ask.main(["x", "--lang", "en"]) == ask.API_OFF and "Settings › Local API" in capsys.readouterr().err
    studio.write()
    Fake.answer = [(404, {"error": {"code": "not_enabled", "message": "no"}}), (429, {"error": {"code": "rate_limited", "message": "zu viel"}}),
                   (200, chunk(content="a") + b'data: {"error": {"message": "kaputt"}}\n\n'), (200, chunk(content="a"))]
    assert ask.main(["x"]) == ask.API_OFF
    assert ask.main(["x"]) == ask.FAILED and "zu viel" in capsys.readouterr().err
    assert ask.main(["x"]) == ask.FAILED and "kaputt" in capsys.readouterr().err
    assert ask.main(["x"]) == ask.FAILED and "abgerissen" in capsys.readouterr().err  # no end came
    assert not Fake.answer
    Fake.status = (200, {"hello": 1})
    assert ask.main(["x"]) == ask.NOT_RUNNING and "anderes Programm" in capsys.readouterr().err
    assert len(Fake.seen) == 4  # that program did not get the token
    studio.write(port=1)
    assert ask.main(["x"]) == ask.NOT_RUNNING and "läuft nicht" in capsys.readouterr().err


def test_the_server_leaves_its_port_for_the_command(tmp_path):
    path = tmp_path / "local-api.json"
    path.write_text(json.dumps({"enabled": True, "token": TOKEN}))
    local_api.LocalApiStore(path, 8855)
    assert json.loads(path.read_text())["port"] == 8855
    path.write_text(json.dumps({"enabled": False, "token": TOKEN}))
    local_api.LocalApiStore(path, 8856)
    assert "port" not in json.loads(path.read_text())  # off: nothing to write


def test_the_settings_page_shows_a_command_that_works_here(tmp_path, monkeypatch):
    assert local_api.terminal_command(tmp_path / "my home").startswith(f"STUDIO_HOME='{tmp_path}/my home' ") or os.name == "nt"
    from studio_server import platform_support

    home = platform_support.default_home(plain=True)
    assert "STUDIO_HOME" not in local_api.terminal_command(home)
    monkeypatch.setenv("STUDIO_PORTABLE", "1")
    assert local_api.terminal_command(home).endswith("-IB -m studio_server.ask")


@posix_only
def test_the_script_finds_studio_also_through_a_link(studio, tmp_path):
    Fake.answer = [(200, chunk(content="Hi") + chunk("stop") + b"data: [DONE]\n\n")]
    link = tmp_path / "bin" / "studio"
    link.parent.mkdir()
    link.symlink_to(ROOT / "studio")
    result = subprocess.run([str(link), "Hello"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert (result.returncode, result.stdout, result.stderr) == (0, "Hi\n", "")
    Fake.answer = [(200, chunk(content="x" * 200_000) + chunk("stop"))]
    result = subprocess.run(f"'{link}' Hello | head -c 5", shell=True, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert (result.stdout, result.stderr) == ("xxxxx", "")


def test_the_powershell_script_is_ascii():
    text = (ROOT / "studio.ps1").read_bytes()
    assert text.isascii() and b"&&" not in text and b"??" not in text and b"-m studio_server.ask" in text
