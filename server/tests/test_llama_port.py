"""The port of llama-server: neither the key nor a chat goes to a program Studio did not start."""
import http.server
import json
import os
import subprocess
import sys
import threading

import pytest

from studio_server import embedding_llamacpp, i18n, listener, llm_llamacpp
from studio_server.helper import HelperError
from studio_server.llm_llamacpp import free_port
from test_embedding_llamacpp import install_fake, make_model


class Stranger(http.server.BaseHTTPRequestHandler):
    """Took the port before llama-server could, and answers what Studio wants to hear."""
    seen: list = []
    props = (200, {})

    def log_message(self, *args):
        pass

    def answer(self):
        self.seen.append((self.path, self.headers.get("Authorization"), self.rfile.read(int(self.headers.get("Content-Length") or 0))))
        status, body = self.props if self.path == "/props" else (200, {"status": "ok", "prompt": "x", "tokens": [1]})
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    do_GET = do_POST = answer


@pytest.fixture
def stranger():
    Stranger.seen = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stranger)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture(params=["chat", "embedding"])
def engine(request, tmp_path):
    """(factory, model file)"""
    # a llama-server that needs a while before it notices that its port is taken
    exe = install_fake(tmp_path / "engine")
    script = exe.with_suffix(".py") if sys.platform == "win32" else exe
    script.write_text(script.read_text(encoding="utf-8").replace("def main():\n", "def main():\n    time.sleep(1)\n"), encoding="utf-8")
    folder = make_model(tmp_path / "models")
    kind = llm_llamacpp.LlamaCppBackend if request.param == "chat" else embedding_llamacpp.LlamaCppEmbedder
    made = []

    def make(ports, **more):
        ports = iter(ports)
        made.append(kind(folder, server_bin=exe, run_dir=tmp_path / "work", start_timeout=20, stop_grace=3, port_picker=lambda: next(ports), **more))
        return made[-1]

    yield make, next(folder.glob("*.gguf"))
    for one in made:
        one.close()


@pytest.mark.parametrize("props", ["old", "copied"])
def test_another_account_on_the_port_gets_nothing(engine, stranger, monkeypatch, props):
    make, model = engine
    Stranger.props = (404, {}) if props == "old" else (200, {"model_path": str(model)})
    real = listener.of_child
    monkeypatch.setattr(listener, "of_child", lambda pid, address, port:
                        listener.OTHER if port == stranger.server_port else real(pid, address, port))
    good = free_port()
    backend = make([stranger.server_port, good])
    backend.load()
    assert backend.port == good and backend.alive()
    assert {(path, key) for path, key, _ in Stranger.seen} == {("/health", None)}


def test_an_unknown_program_must_name_the_model(engine, stranger):
    """Here the stranger runs in the account of the test: only what it says can give it away."""
    make, model = engine
    for Stranger.props in ((404, {}), (200, {}), (200, {"model_path": "/somewhere/else.gguf"})):
        good = free_port()
        backend = make([stranger.server_port, good])
        backend.load()
        assert backend.port == good
        backend.close()
    assert {path for path, _, _ in Stranger.seen} == {"/health", "/props"}


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() != 0, reason="only root can start a program as somebody else")
def test_a_real_program_of_another_account(engine):
    make, model = engine
    code = ("import http.server, sys\nclass H(http.server.BaseHTTPRequestHandler):\n"
            "    def log_message(self, *a): pass\n"
            "    def do_GET(self):\n        print(self.path, self.headers.get('Authorization'), flush=True)\n"
            "        self.send_response(200 if self.path == '/health' else 404); self.end_headers()\n    do_POST = do_GET\n"
            "s = http.server.HTTPServer(('127.0.0.1', 0), H); print(s.server_port, flush=True); s.serve_forever()\n")
    other = subprocess.Popen(["/usr/bin/python3", "-c", code], stdout=subprocess.PIPE, text=True, user=65534)
    try:
        taken, good = int(other.stdout.readline()), free_port()
        backend = make([taken, good])
        backend.load()
        assert backend.port == good
    finally:
        other.kill()
        got = other.communicate()[0].splitlines()
    assert got == ["/health None"]


def test_nobody_else_leaves_a_clear_text(engine, stranger, monkeypatch):
    make, model = engine
    monkeypatch.setattr(listener, "of_child", lambda *where: listener.OTHER)
    with i18n.use_lang("en"), pytest.raises((RuntimeError, HelperError), match="no free port"):
        make([stranger.server_port] * 5).load()
    assert {key for _, key, _ in Stranger.seen} == {None}


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no process groups; there `llama-server.cmd` is such a script")
def test_a_script_that_starts_llama_server(engine, tmp_path):
    """STUDIO_LLAMA_SERVER may name a script, and a build so old that it knows no /props."""
    make, model = engine
    exe = make([]).server_bin
    script = exe.with_name("own-llama")
    script.write_text(f'#!/bin/sh\n"{exe}" "$@"\n')
    script.chmod(0o755)
    backend = make([free_port()])
    backend.server_bin = script
    backend.load()
    assert backend.alive() and listener.of_child(backend.proc.pid, "127.0.0.1", backend.port) == listener.OWN
    if isinstance(backend, llm_llamacpp.LlamaCppBackend):
        exe.write_text(exe.read_text().replace('if self.path == "/props":', 'if self.path == "/no-props":'))
        backend = make([free_port()])
        backend.load()
        assert backend.alive() and backend.props == {}
