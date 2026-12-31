"""Update check only on a click, update of git installs, restart convention (update_check.py)."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import sys
import threading
import tomllib
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath, PureWindowsPath

import httpx
import pytest
from fastapi.testclient import TestClient

from studio_server import i18n, update_check
from studio_server.update_check import (
    RELEASES_URL,
    UPDATE_REMOTES,
    UpdateError,
    UpdateManager,
    shell_kind,
    version_tuple,
)

from conftest import wait_for

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def release(tag="v2.1.0", **extra) -> dict:
    return {"tag_name": tag, "name": f"Cloudfree Studio {tag}", "html_url": f"{RELEASES_URL}/tag/{tag}",
            "published_at": "2026-12-20T10:00:00Z", "body": "## Changes\n- meter\n- <b>export</b>", "draft": False,
            "prerelease": False, **extra}


class Api:
    """Fake GitHub releases API on httpx.MockTransport (no network)."""

    def __init__(self, status=200, body=None, headers=None, exc: Exception | None = None):
        self.status, self.body, self.headers, self.exc = status, body, headers or {}, exc
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.exc is not None:
            raise self.exc
        content = self.body if isinstance(self.body, bytes) else json.dumps(self.body if self.body is not None
                                                                            else release()).encode()
        return httpx.Response(self.status, content=content, headers=self.headers)

    @property
    def transport(self):
        return httpx.MockTransport(self)


def NO_DNS(url: str) -> list[str]:  # noqa: N802 - tests never resolve api.github.com
    return []


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def manager(tmp_path, api=None, **kw) -> UpdateManager:
    kw.setdefault("version", "2.0.0")
    kw.setdefault("repo", tmp_path / "archive")
    kw.setdefault("env", {})
    kw.setdefault("resolver", NO_DNS)
    return UpdateManager(logs_dir=tmp_path / "logs", transport=(api or Api()).transport, **kw)


@pytest.fixture(autouse=True)
def _reset_restart_flag():
    yield
    update_check._set_restart(False)


# ---- check -----------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_check_finds_a_newer_release(tmp_path):
    api = Api()
    m = manager(tmp_path, api)
    view = await m.run_check()
    check = view["check"]
    assert check["state"] == "ok" and check["newer"] is True and check["latest"] == "2.1.0" and check["tag"] == "v2.1.0"
    assert check["url"] == f"{RELEASES_URL}/tag/v2.1.0" and check["notes"].startswith("## Changes")
    assert check["error"] is None and check["published_at"] == "2026-12-20T10:00:00Z"
    assert view["current"] == "2.0.0" and view["releases_url"] == RELEASES_URL
    assert view["install"]["kind"] == "archive" and view["install"]["reason"] == "not_git"
    # exactly one request, with the documented headers and nothing else
    assert len(api.requests) == 1
    req = api.requests[0]
    assert str(req.url) == update_check.API_URL and req.method == "GET"
    assert req.headers["accept"] == "application/vnd.github+json"
    assert req.headers["user-agent"] == "CloudfreeStudio/2.0.0 (update check)"
    assert "authorization" not in req.headers and "cookie" not in req.headers


@pytest.mark.anyio
@pytest.mark.parametrize("version,newer", [("2.1.0", False), ("2.2.0", False), ("2.0.9", True), ("1.9.0", True)])
async def test_up_to_date_only_after_a_successful_check(tmp_path, version, newer):
    view = await manager(tmp_path, version=version).run_check()
    assert view["check"]["state"] == "ok" and view["check"]["newer"] is newer


@pytest.mark.anyio
@pytest.mark.parametrize("api,code,status", [
    (Api(exc=httpx.ConnectError("no route")), "offline", None),
    (Api(exc=httpx.ReadTimeout("slow")), "timeout", None),
    (Api(status=403, headers={"x-ratelimit-remaining": "0"}), "rate_limited", 403),
    (Api(status=429), "rate_limited", 429),
    (Api(status=404, body={"message": "Not Found"}), "http", 404),
    (Api(status=500), "http", 500),
    (Api(status=302, headers={"location": "https://elsewhere.example/"}), "http", 302),
    (Api(body=b"<html>not json"), "bad_response", None),
    (Api(body=[1, 2]), "bad_response", None),
    (Api(body=release(tag="latest")), "bad_response", None),
    (Api(body=release(tag="v2.1")), "bad_response", None),
    (Api(body=release(tag="v2.1.0\n", html_url=f"{RELEASES_URL}/tag/v2.1.0")), "bad_response", None),
    (Api(body=release(tag="v2.1.\u0663")), "bad_response", None),
    (Api(body=release(html_url="https://evil.example/x")), "bad_response", None),
    (Api(body=release(html_url="javascript:alert(1)")), "bad_response", None),
    (Api(body=release(prerelease=True)), "bad_response", None),
    (Api(body=b"{" + b" " * (update_check.MAX_BODY_BYTES + 10) + b"}"), "bad_response", 200),
])
async def test_a_failed_check_is_never_up_to_date(tmp_path, api, code, status):
    view = await manager(tmp_path, api).run_check()
    check = view["check"]
    assert check["state"] == "error" and check["newer"] is False and check["latest"] is None
    assert check["error"]["code"] == code and check["error"]["status"] == status
    assert check["error"]["detail"]  # localized text
    assert not UPDATE_REMOTES


@pytest.mark.anyio
async def test_error_detail_follows_the_language(tmp_path):
    m = manager(tmp_path, Api(status=503))
    await m.run_check()
    with i18n.use_lang("en"):
        assert "HTTP 503" in (await m.view())["check"]["error"]["detail"]
    with i18n.use_lang("de"):
        assert "Fehler geantwortet (HTTP 503)" in (await m.view())["check"]["error"]["detail"]


@pytest.mark.anyio
async def test_notes_and_names_are_capped(tmp_path):
    body = release(body="x" * 50_000, name="n" * 999)
    check = (await manager(tmp_path, Api(body=body)).run_check())["check"]
    assert len(check["notes"]) == update_check.NOTES_MAX and len(check["name"]) == update_check.NAME_MAX


@pytest.mark.anyio
async def test_single_flight_and_minimum_interval(tmp_path):
    clock = Clock()
    m = manager(tmp_path, clock=clock)
    await m.run_check()
    with pytest.raises(UpdateError) as err:
        await m.run_check()
    assert err.value.status == 429 and err.value.code == "update.too_soon"
    clock.now += update_check.MIN_CHECK_INTERVAL
    await m.run_check()
    m._checking = True
    clock.now += 60
    with pytest.raises(UpdateError) as err:
        await m.run_check()
    assert err.value.status == 409 and err.value.code == "update.check_running"


class _Handler(BaseHTTPRequestHandler):
    seen: list = []
    remotes_during: list = []
    redirect = False

    def do_GET(self):  # noqa: N802
        type(self).seen.append(dict(self.headers))
        type(self).remotes_during.append(UPDATE_REMOTES.hosts())
        if type(self).redirect:
            self.send_response(301)
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.end_headers()
            return
        data = json.dumps(release()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.mark.anyio
async def test_real_http_path_against_a_local_fake_server(tmp_path, monkeypatch):
    """The real httpx path (no MockTransport) against a fake API on loopback."""
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret_should_never_leave")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")  # trust_env off: ignored
    _Handler.seen, _Handler.remotes_during, _Handler.redirect = [], [], False
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/repos/x/releases/latest"
        m = UpdateManager(logs_dir=tmp_path, repo=tmp_path, api_url=url, version="2.0.0", env={})
        view = await m.run_check()
        assert view["check"]["state"] == "ok" and view["check"]["newer"] is True
        headers = {k.lower(): v for k, v in _Handler.seen[0].items()}
        assert "authorization" not in headers and "cookie" not in headers
        assert "ghp_secret" not in json.dumps(headers)
        # the peer is known to the network self-test while the request runs, and gone afterwards
        assert "127.0.0.1" in _Handler.remotes_during[0] and not UPDATE_REMOTES
        # redirects are not followed
        _Handler.redirect = True
        m2 = UpdateManager(logs_dir=tmp_path, repo=tmp_path, api_url=url, version="2.0.0", env={})
        view = await m2.run_check()
        assert view["check"]["error"]["code"] == "http" and view["check"]["error"]["status"] == 301
        assert len(_Handler.seen) == 2
    finally:
        server.shutdown()


def test_versions_and_shell_detection():
    assert version_tuple("v2.10.3") == (2, 10, 3) and version_tuple("2.1.0.dev1") == (2, 1, 0)
    assert version_tuple("x") is None
    assert shell_kind({"CLOUDFREE_APP": "1"}) == "mac-app" and shell_kind({"CLOUDFREE_APP": "desktop"}) == "desktop"
    assert shell_kind({}) is None and shell_kind({"CLOUDFREE_APP": "other"}) is None
    assert update_check.current_version()


# ---- install detection -----------------------------------------------------------------------
def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def make_repo(tmp_path: Path, tags=("v2.0.0",), script=True) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "commit.gpgsign", "false")
    git(repo, "config", "tag.gpgsign", "false")
    (repo / "README.md").write_text("x\n")
    if script:
        (repo / "setup.sh").write_text("#!/bin/sh\n")
        (repo / "setup.ps1").write_text("# x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    for tag in tags:
        git(repo, "tag", tag)
    return repo


@needs_git
def test_install_detection(tmp_path):
    repo = make_repo(tmp_path, tags=("v2.0.0", "v2.0.1", "nightly"))
    m = UpdateManager(logs_dir=tmp_path, repo=repo, env={"CLOUDFREE_APP": "1"}, version="2.0.1")
    info = m.detect_install()
    assert info == {"kind": "git", "can_apply": True, "reason": None, "head": "v2.0.1", "shell": "mac-app",
                    "restart": "auto", "package": None}
    # a changed tracked file: dirty (untracked files do not count)
    (repo / "notes.txt").write_text("mine")
    assert m.detect_install()["can_apply"] is True
    (repo / "README.md").write_text("changed\n")
    assert m.detect_install()["reason"] == "dirty"
    git(repo, "checkout", "-q", "README.md")
    # a commit after the tag: a development checkout
    (repo / "dev.txt").write_text("dev")
    git(repo, "add", "dev.txt")
    git(repo, "commit", "-q", "-m", "dev")
    info = m.detect_install()
    assert info["reason"] == "not_on_release" and info["head"] is None and info["can_apply"] is False
    # no git on PATH
    assert UpdateManager(logs_dir=tmp_path, repo=repo, git=None, env={}).detect_install()["reason"] == "no_git"
    # unknown OS
    assert UpdateManager(logs_dir=tmp_path, repo=repo, os_name="other", env={}).detect_install()["reason"] == "unsupported"


@needs_git
def test_install_without_script(tmp_path):
    repo = make_repo(tmp_path, script=False)
    info = UpdateManager(logs_dir=tmp_path, repo=repo, env={}).detect_install()
    assert info["reason"] == "no_script" and info["head"] == "v2.0.0" and info["restart"] == "manual"


def test_archive_install(tmp_path):
    info = UpdateManager(logs_dir=tmp_path, repo=tmp_path, env={"CLOUDFREE_APP": "desktop"}).detect_install()
    assert info["kind"] == "archive" and info["reason"] == "not_git" and info["shell"] == "desktop"


def test_commands_per_os(tmp_path):
    mac = UpdateManager(logs_dir=tmp_path, repo=tmp_path, os_name="macos", env={})
    assert mac.command("v2.1.0") == ["bash", str(tmp_path / "setup.sh"), "--update", "--tag", "v2.1.0", "--yes"]
    win = UpdateManager(logs_dir=tmp_path, repo=tmp_path, os_name="windows", env={})
    assert win.command("v2.1.0") == ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                     str(tmp_path / "setup.ps1"), "-Update", "-Tag", "v2.1.0", "-Yes"]


# ---- apply through the API -------------------------------------------------------------------
FAKE_SETUP = r'''
import os, sys
code = int(sys.argv[2])
assert os.environ.get("STUDIO_UPDATE_FROM_APP") == "1"
assert sys.stdin.read() == ""
print("::previous v2.0.0", flush=True)
for step in ("fetch", "checkout", "python", "web"):
    print("::step " + step, flush=True)
    print("working on " + step, flush=True)
    if (code, step) in ((5, "fetch"), (3, "checkout")):
        sys.exit(code)
    if code == 7 and step == "web":
        print("::error build", flush=True)
        print("git checkout v2.0.0", flush=True)
        sys.exit(7)
if code:
    sys.exit(code)
print("::done " + sys.argv[1], flush=True)
'''


@pytest.fixture
def setup_script(tmp_path):
    path = tmp_path / "fake_setup.py"
    path.write_text(FAKE_SETUP)
    return path


def app_with(make_app, tmp_path, *, repo, exit_code=0, env=None, api=None, setup_script=None):
    m = UpdateManager(logs_dir=tmp_path / "logs", repo=repo, transport=(api or Api()).transport, version="2.0.0",
                      env=env if env is not None else {},
                      command=lambda tag: [sys.executable, str(setup_script), tag, str(exit_code)], resolver=NO_DNS)
    app = make_app(updates=m)
    return app, m


def client_for(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000),
                      headers={"X-Cloudfree-Lang": "en"})


@needs_git
def test_apply_runs_the_setup_script_and_reports_progress(make_app, tmp_path, setup_script):
    repo = make_repo(tmp_path)
    api = Api()
    app, m = app_with(make_app, tmp_path, repo=repo, api=api, setup_script=setup_script)
    with client_for(app) as c:
        view = c.get("/api/update").json()
        assert view["check"] is None and view["install"]["can_apply"] is True and api.requests == []
        assert c.get("/api/status").json()["update"] == {"apply": "idle", "locked": False, "remind": False, "news": None}
        # apply needs a check that found exactly this newer version
        r = c.post("/api/update/apply", json={"tag": "v2.1.0", "confirm": True})
        assert r.status_code == 409 and r.json()["code"] == "update.check_first"
        assert c.post("/api/update/check").json()["check"]["newer"] is True
        r = c.post("/api/update/apply", json={"tag": "v2.2.0", "confirm": True})
        assert r.status_code == 409 and r.json()["code"] == "update.check_first"
        assert c.post("/api/update/apply", json={"tag": "v2.1.0"}).status_code == 422
        assert c.post("/api/update/apply", json={"tag": "main", "confirm": True}).status_code == 422
        # restart before anything was applied
        r = c.post("/api/update/restart", json={"confirm": True})
        assert r.status_code == 409 and r.json()["code"] == "update.nothing_to_restart"

        r = c.post("/api/update/apply", json={"tag": "v2.1.0", "confirm": True})
        assert r.status_code == 202 and r.json()["apply"]["state"] == "running"
        assert r.json()["apply"]["target"] == "v2.1.0"
        view = wait_for(lambda: (v := c.get("/api/update").json())["apply"]["state"] != "running" and v, 20)
        apply = view["apply"]
        assert apply["state"] == "done" and apply["exit_code"] == 0 and apply["restart_needed"] is True
        assert apply["step"] == "web" and apply["previous"] == "v2.0.0" and apply["error"] is None
        assert "::done v2.1.0" in apply["log_tail"] and "working on python" in apply["log_tail"]
        log_text = (tmp_path / "logs" / "update.log").read_text()
        assert "update to v2.1.0" in log_text and "::step fetch" in log_text
        assert c.get("/api/status").json()["update"] == {"apply": "done", "locked": True, "remind": False, "news": None}
        # still only the one request of the click
        assert len(api.requests) == 1

        assert c.post("/api/update/restart", json={}).status_code == 422
        r = c.post("/api/update/restart", json={"confirm": True})
        assert r.status_code == 202 and r.json() == {"restarting": True, "mode": "manual"}
        assert update_check.restart_requested() is True


@needs_git
@pytest.mark.parametrize("code", [3, 5, 7, 9])
def test_failed_apply_explains_the_exit_code(make_app, tmp_path, setup_script, code):
    repo = make_repo(tmp_path)
    app, m = app_with(make_app, tmp_path, repo=repo, exit_code=code, setup_script=setup_script)
    with client_for(app) as c:
        c.post("/api/update/check")
        assert c.post("/api/update/apply", json={"tag": "v2.1.0", "confirm": True}).status_code == 202
        view = wait_for(lambda: (v := c.get("/api/update").json())["apply"]["state"] != "running" and v, 20)
        apply = view["apply"]
        assert apply["state"] == "failed" and apply["exit_code"] == code and apply["restart_needed"] is False
        if code == 7:
            assert "could not be set up completely" in apply["error"] and "git checkout v2.0.0" in apply["log_tail"]
        elif code == 9:
            assert "exit code 9" in apply["error"]
        else:
            assert apply["error"]
        # the same version again, and once files were replaced also the one before it and the restart
        assert apply["retry"] == "v2.1.0"
        assert apply["back"] == ("v2.0.0" if code in (7, 9) else None) and apply["locked"] is (code in (7, 9))
        assert c.post("/api/update/restart", json={"confirm": True}).status_code == (202 if code in (7, 9) else 409)


@needs_git
def test_after_a_failure_the_same_version_and_the_one_before_can_be_installed(make_app, tmp_path, setup_script):
    app, m = app_with(make_app, tmp_path, repo=make_repo(tmp_path), exit_code=7, setup_script=setup_script)
    with client_for(app) as c:
        c.post("/api/update/check")
        def run(tag):
            r = c.post("/api/update/apply", json={"tag": tag, "confirm": True})
            assert r.status_code == 202, r.text
            return wait_for(lambda: (v := c.get("/api/update").json())["apply"]["state"] != "running" and v, 20)["apply"]

        assert run("v2.1.0")["state"] == "failed"
        m.check = None  # neither needs GitHub to answer once more
        assert run("v2.1.0")["state"] == "failed"
        m._command = lambda tag: [sys.executable, str(setup_script), tag, "0"]
        done = run("v2.0.0")
        assert done["state"] == "done" and done["target"] == "v2.0.0" and done["restart_needed"] is True
        assert done["retry"] is None and done["back"] is None
        # after that only what a check has found
        assert c.post("/api/update/apply", json={"tag": "v2.1.0", "confirm": True}).status_code == 409


@needs_git
@pytest.mark.parametrize("note, version, text, back", [
    ("v2.1.0 v2.0.0 failed", "2.0.0", "went back to version 2.0.0 by itself", None),
    ("v2.1.0 v2.0.0", "2.1.0", "not finished yet", "v2.0.0"),
    ("v2.1.0 v2.0.0 ready", "2.0.0", "not finished yet", "v2.0.0"),
    ("v2.1.0 v2.0.0 failed", "2.1.0", None, None),   # that version came another way since
    ("v2.1.0", "2.0.0", None, None),
    ("$(reboot) v2.0.0", "2.0.0", None, None),
])
def test_a_start_after_an_update_that_stopped_says_so(tmp_path, note, version, text, back):
    repo = make_repo(tmp_path)
    (repo / ".git" / "studio-update").write_text(note + "\n")
    m = manager(tmp_path, repo=repo, version=version)
    with i18n.use_lang("en"):
        apply = asyncio.run(m.view())["apply"]
    assert (apply["state"] == "failed") is bool(text) and (text or "") in (apply["error"] or "")
    assert apply["retry"] == ("v2.1.0" if text else None) and apply["back"] == back
    assert apply["locked"] is False  # Studio did start: what is there fits together


@needs_git
def test_the_page_says_once_that_an_update_went_back_and_the_reminder_comes_again(make_app, tmp_path, setup_script):
    repo, store = make_repo(tmp_path), tmp_path / "update-check.json"
    note = repo / ".git" / "studio-update"
    def start():
        return manager(tmp_path, Api(), repo=repo, store=store)

    note.write_text("v2.1.0 v2.0.0\n")
    assert start().status_view()["news"] == {"how": "unfinished", "version": "2.1.0", "previous": "2.0.0"}
    note.write_text("v2.1.0 v2.0.0 failed\n")
    m = start()
    assert m.status_view() == {"apply": "failed", "locked": False, "remind": False,
                               "news": {"how": "back", "version": "2.1.0", "previous": "2.0.0"}}
    m.later()  # seen: not again, also not after the next start
    assert m.news() is None and start().news() is None
    aged(store, 61, "since", "asked_at")
    assert start().remind() is True
    # a second try that ends the same way is news again
    app, m = app_with(make_app, tmp_path, repo=repo, setup_script=setup_script)
    m.store = store
    m._load()
    with client_for(app) as c:
        assert c.post("/api/update/check").status_code == 200
        assert c.post("/api/update/apply", json={"tag": "v2.1.0", "confirm": True}).status_code == 202
        assert c.get("/api/status").json()["update"]["news"] is None
        wait_for(lambda: c.get("/api/update").json()["apply"]["state"] == "done", 20)
    assert start().news() is not None


# ---- the last check, the reminder and the file for a ready-made app -------------------------------
def aged(store: Path, days: int, *fields: str) -> None:
    data = json.loads(store.read_text())
    for field in fields:
        data[field] = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    store.write_text(json.dumps(data))


def test_the_last_check_is_kept_without_a_network(tmp_path):
    store, api = tmp_path / "update-check.json", Api()
    first = manager(tmp_path, api, store=store)
    asyncio.run(first.run_check())
    again = manager(tmp_path, api, store=store)
    assert again.check == first.check and again.check["newer"] is True
    assert manager(tmp_path, api, store=store, version="2.1.0").check["newer"] is False  # installed by now
    # a failed check does not replace the last good one
    asyncio.run(manager(tmp_path, Api(exc=httpx.ConnectError("no")), store=store).run_check())
    assert manager(tmp_path, api, store=store).check["tag"] == "v2.1.0"
    for broken in ("", "[]", '{"check": {"state": "ok", "tag": "x; rm"}, "since": 5, "asked_at": "soon"}'):
        store.write_text(broken)
        m = manager(tmp_path, api, store=store)
        assert m.check is None and m.remind() is False
    assert len(api.requests) == 1


def test_the_reminder_needs_two_months_and_no_network(tmp_path, monkeypatch):
    store, api = tmp_path / "update-check.json", Api()
    assert manager(tmp_path, api, store=store).remind() is False
    aged(store, 59, "since")
    assert manager(tmp_path, api, store=store).remind() is False
    aged(store, 61, "since")
    m = manager(tmp_path, api, store=store)
    assert m.remind() is True and m.status_view()["remind"] is True
    # another version since: its age counts from today
    assert manager(tmp_path, api, store=tmp_path / "x.json", version="2.0.1").remind() is False
    m.later()
    assert m.remind() is False and manager(tmp_path, api, store=store).remind() is False
    aged(store, 61, "asked_at")
    m = manager(tmp_path, api, store=store)
    assert m.remind() is True
    monkeypatch.setattr("studio_server.enterprise.enabled", lambda: True)
    assert m.remind() is False  # there the network is closed anyway
    monkeypatch.undo()
    assert api.requests == []
    # looked, but GitHub did not answer: quiet for this run, not for two more months
    offline = manager(tmp_path, Api(exc=httpx.ConnectError("no")), store=store)
    asyncio.run(offline.run_check())
    assert offline.remind() is False and manager(tmp_path, api, store=store).remind() is True


ASSETS = [f"Cloudfree-Studio-2.1.0-{x}" for x in ("source.tar", "appimage-source.tar")] + ["SHA256SUMS.txt"] + [
    "Cloudfree-2.1.0-macOS-arm64.zip", "Cloudfree-Studio_2.1.0_x64-setup.exe", "Cloudfree-Studio_2.1.0_x64_en-US.msi",
    "Cloudfree-Studio_2.1.0_amd64.AppImage", "Cloudfree-Studio_2.1.0_amd64.deb"]


@pytest.mark.parametrize("os_name, place, shell, name", [
    ("macos", PurePosixPath("/Applications/Cloudfree.app/Contents/Resources/studio"), "1", "Cloudfree-2.1.0-macOS-arm64.zip"),
    ("windows", PureWindowsPath(r"C:\Users\Ada\AppData\Local\Cloudfree Studio\studio"), "desktop", "Cloudfree-Studio_2.1.0_x64-setup.exe"),
    ("windows", PureWindowsPath(r"c:\program files\Cloudfree Studio\studio"), "desktop", "Cloudfree-Studio_2.1.0_x64_en-US.msi"),
    ("linux", PurePosixPath("/usr/lib/Cloudfree Studio/studio"), "desktop", "Cloudfree-Studio_2.1.0_amd64.deb"),
    ("linux", PurePosixPath("/tmp/.mount_Cloudf/usr/lib/Cloudfree Studio/studio"), "desktop", "Cloudfree-Studio_2.1.0_amd64.AppImage"),
    ("linux", PurePosixPath("/home/ada/website"), None, None),
])
def test_a_ready_made_app_gets_exactly_its_file(tmp_path, monkeypatch, os_name, place, shell, name):
    monkeypatch.setattr(update_check.platform, "machine", lambda: "arm64")
    url = f"{RELEASES_URL}/download/v2.1.0/"
    body = release(assets=[None, {"name": 5}, *({"name": n, "browser_download_url": url + n} for n in ASSETS)])
    m = manager(tmp_path, Api(body=body), os_name=os_name, env={"ProgramFiles": r"C:\Program Files", **({"CLOUDFREE_APP": shell} if shell else {})})
    m.repo = place
    assert m._parse(json.dumps(body).encode())["file"] == ({"name": name, "url": url + name} if name else None)
    # a file that lies elsewhere is not offered
    for asset in body["assets"][2:]:
        asset["browser_download_url"] = "https://example.org/" + asset["name"]
    assert m._parse(json.dumps(body).encode())["file"] is None


@needs_git
def test_apply_is_refused_when_busy_or_not_possible(make_app, tmp_path, setup_script, fake_engine):
    repo = make_repo(tmp_path)
    app, m = app_with(make_app, tmp_path, repo=repo, env={"CLOUDFREE_APP": "1"}, setup_script=setup_script)
    with client_for(app) as c:
        c.post("/api/update/check")
        fake_engine.configure(hold_at=1)
        c.post("/api/jobs", json={"prompt": "a fox", "preset": "entwurf", "width": 1216, "height": 896})
        wait_for(lambda: fake_engine.holding)
        r = c.post("/api/update/apply", json={"tag": "v2.1.0", "confirm": True})
        assert r.status_code == 409 and r.json()["code"] == "update.busy"
        fake_engine.release()
        wait_for(lambda: c.get("/api/status").json()["workbench"] == "frei", 10)
        # a dirty tree: cannot apply
        (repo / "README.md").write_text("changed")
        r = c.post("/api/update/apply", json={"tag": "v2.1.0", "confirm": True})
        assert r.status_code == 409 and r.json()["code"] == "update.cannot_apply"
        assert c.get("/api/update").json()["install"]["reason"] == "dirty"
        git(repo, "checkout", "-q", "README.md")
        assert c.post("/api/update/apply", json={"tag": "v2.1.0", "confirm": True}).status_code == 202
        wait_for(lambda: c.get("/api/update").json()["apply"]["state"] == "done", 20)
        r = c.post("/api/update/restart", json={"confirm": True})
        assert r.json()["mode"] == "auto"


def test_archive_install_gets_the_release_page(make_app, tmp_path, setup_script):
    app, _m = app_with(make_app, tmp_path, repo=tmp_path / "unpacked", setup_script=setup_script)
    with client_for(app) as c:
        c.post("/api/update/check")
        r = c.post("/api/update/apply", json={"tag": "v2.1.0", "confirm": True})
        assert r.status_code == 409 and r.json()["code"] == "update.cannot_apply"
        view = c.get("/api/update").json()
        assert view["install"]["kind"] == "archive" and view["releases_url"] == RELEASES_URL


# ---- never automatic ---------------------------------------------------------------------------
def test_nothing_checks_on_its_own(make_app, tmp_path, setup_script):
    api = Api()
    app, _m = app_with(make_app, tmp_path, repo=tmp_path, api=api, setup_script=setup_script)
    with client_for(app) as c:
        for path in ("/api/status", "/api/update", "/api/diagnose", "/api/sicherheit", "/"):
            c.get(path)
        assert api.requests == []
        assert c.get("/api/status").json()["security"]["network"]["update_active"] is False
        c.post("/api/update/check")
        assert len(api.requests) == 1


def test_only_the_route_starts_a_check():
    root = Path(update_check.__file__).parent
    import re

    pattern = re.compile(r"\.run_check\(|\b_fetch\(")
    callers = [p.name for p in root.glob("*.py") if pattern.search(p.read_text(encoding="utf-8"))]
    assert sorted(callers) == ["app.py", "update_check.py"]
    app_src = (root / "app.py").read_text(encoding="utf-8")
    assert len(pattern.findall(app_src)) == 1 and '@app.post("/api/update/check")' in app_src


def test_update_check_is_same_origin_only(client):
    assert client.post("/api/update/check", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/update/check", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_netwatch_treats_update_peers_like_downloads(tmp_path):
    from studio_server.netwatch import NetWatch, Socket

    sockets = [Socket(1, "python3.13", "TCP", "10.0.0.2:5000->140.82.121.6:443", "ESTABLISHED")]
    nw = NetWatch(holder_kind=lambda: "text", engine_pid_file=lambda: None, sampler=lambda pids: sockets,
                  available=True, download_hosts=lambda: UPDATE_REMOTES.hosts(), update_active=lambda: bool(UPDATE_REMOTES))
    UPDATE_REMOTES.add("140.82.121.6")
    try:
        nw._session = type("S", (), {"kind": "text", "samples": 0, "download_samples": 0, "findings": []})()
        nw.sample_once()
        assert nw._session.findings == [] and nw.view()["update_active"] is True
    finally:
        UPDATE_REMOTES.remove("140.82.121.6")
    assert nw.view()["update_active"] is False



# ---- no new work between the update and the restart (review SEC-1) ------------------------------
def test_lock_covers_running_done_and_failed_after_checkout(tmp_path):
    m = manager(tmp_path)
    assert m.locked is False
    for state, step, restart, locked in [
        ("running", None, False, True),
        ("done", "web", True, True),
        ("done", "fetch", False, False),      # ::uptodate: nothing changed
        ("failed", "fetch", False, False),    # exit 5: nothing changed
        ("failed", "checkout", False, False),  # exit 3: the checkout did not happen
        ("failed", "python", False, True),    # exit 7: new code, dependencies not finished
        ("failed", "web", False, True),
    ]:
        m.apply_state = {**m._idle_apply(), "state": state, "step": step, "restart_needed": restart}
        assert m.locked is locked, (state, step)
        assert m.status_view()["locked"] is locked


@needs_git
def test_work_is_refused_until_the_restart(make_app, tmp_path, setup_script):
    repo = make_repo(tmp_path)
    app, m = app_with(make_app, tmp_path, repo=repo, setup_script=setup_script)
    studio = app.state.studio
    with client_for(app) as c:
        assert c.post("/api/chats", json={}).status_code == 201
        c.post("/api/update/check")
        assert c.post("/api/update/apply", json={"tag": "v2.1.0", "confirm": True}).status_code == 202
        wait_for(lambda: c.get("/api/update").json()["apply"]["state"] == "done", 20)
        assert c.get("/api/update").json()["apply"]["locked"] is True
        # new work: refused with a reason, reading still works
        r = c.post("/api/jobs", json={"prompt": "a fox", "preset": "entwurf", "width": 1216, "height": 896})
        assert r.status_code == 409 and r.json()["code"] == "update.locked" and "Restart" in r.json()["detail"]
        r = c.post("/api/chats", json={})
        assert r.status_code == 409 and r.json()["code"] == "update.locked"
        assert c.get("/api/status").status_code == 200 and c.get("/api/chats").status_code == 200
        # background work and queued image jobs wait too
        from studio_server.i18n import msg

        assert studio.idle_gate.busy_reason() == msg("update.locked_short")
        assert studio.jobs.update_gate() == ("update", msg("update.locked_short"))
        # the restart itself is allowed
        r = c.post("/api/update/restart", json={"confirm": True})
        assert r.status_code == 202


def test_local_api_refuses_runs_while_locked(tmp_path):
    from studio_server.local_api import ApiError, LocalApi, LocalApiStore

    m = manager(tmp_path)
    studio = type("S", (), {"updates": m})()
    api = LocalApi(studio, LocalApiStore(tmp_path / "local-api.json"))
    api.check_update()  # not locked: nothing happens
    m.apply_state = {**m._idle_apply(), "state": "running"}
    with pytest.raises(ApiError) as err:
        api.check_update()
    assert err.value.status == 503 and err.value.code == "update_pending"
    assert err.value.headers["Retry-After"] == "60"


# ---- reading the setup output (review SEC-2) ----------------------------------------------------
LONG_LINE_SETUP = r"""
import sys
sys.stdout.write("::step web\n")
sys.stdout.write("x" * 200_000)          # a progress line without a break, far over 64 KiB
sys.stdout.write("\rbuilt 10%\rbuilt 100%\r\n")
sys.stdout.write("::done " + sys.argv[1] + "\n")
sys.stdout.flush()
"""


@pytest.mark.anyio
async def test_a_very_long_output_line_does_not_hang_the_update(tmp_path):
    script = tmp_path / "long.py"
    script.write_text(LONG_LINE_SETUP)
    m = manager(tmp_path, repo=tmp_path, command=lambda tag: [sys.executable, str(script), tag])
    m.check = {"state": "ok", "tag": "v2.1.0", "newer": True}
    m._install = {"can_apply": True, "head": "v2.0.0"}
    m._install_at = m.clock()
    m.busy = lambda: False
    m.apply_state = {**m._idle_apply(), "state": "running"}
    m._task = __import__("asyncio").create_task(m._apply("v2.1.0"))
    await m.wait()
    assert m.apply_state["state"] == "done" and m.apply_state["restart_needed"] is True
    tail = list(m._tail)
    assert "built 100%" in tail and "::done v2.1.0" in tail
    assert max(len(line) for line in tail) <= update_check.LOG_LINE_MAX


@pytest.mark.anyio
async def test_an_unexpected_read_error_ends_in_failed(tmp_path, monkeypatch):
    script = tmp_path / "slow.py"
    script.write_text("import time\nprint('::step fetch', flush=True)\ntime.sleep(30)\n")
    m = manager(tmp_path, repo=tmp_path, command=lambda tag: [sys.executable, str(script), tag])

    async def broken(self, stream):
        await stream.read(10)
        raise ValueError("boom")

    monkeypatch.setattr(UpdateManager, "_read_output", broken)
    m.apply_state = {**m._idle_apply(), "state": "running"}
    import asyncio

    m._task = asyncio.create_task(m._apply("v2.1.0"))
    await asyncio.wait_for(m.wait(), 20)
    assert m.apply_state["state"] == "failed" and m.apply_state["exit_code"] is None
    assert m._proc is None and m.running is False


# ---- stopping the whole tree (review SEC-3) --------------------------------------------------------
TREE_SETUP = r"""
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(sys.argv[2], "w").write(str(child.pid))
print("::step python", flush=True)
time.sleep(60)
"""


@pytest.mark.anyio
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups (Windows uses taskkill /T)")
async def test_close_stops_the_setup_child_and_its_children(tmp_path):
    import asyncio
    import os

    from studio_server.platform_support import pid_alive

    script = tmp_path / "tree.py"
    script.write_text(TREE_SETUP)
    pid_file = tmp_path / "grandchild.pid"
    m = manager(tmp_path, repo=tmp_path, command=lambda tag: [sys.executable, str(script), tag, str(pid_file)])
    m.apply_state = {**m._idle_apply(), "state": "running"}
    m._task = asyncio.create_task(m._apply("v2.1.0"))
    for _ in range(500):
        if pid_file.exists() and pid_file.read_text().strip() and m.apply_state["step"] == "python":
            break
        await asyncio.sleep(0.02)
    grandchild = int(pid_file.read_text())
    assert pid_alive(grandchild)
    await asyncio.wait_for(m.close(), 20)
    for _ in range(250):
        if not pid_alive(grandchild):
            break
        await asyncio.sleep(0.02)
    alive = pid_alive(grandchild)
    if alive:  # do not leave it behind if the test fails
        os.kill(grandchild, 9)
    assert not alive
    assert m.apply_state["state"] == "failed"


@pytest.mark.anyio
async def test_two_updates_at_once_start_only_one(tmp_path, monkeypatch):
    started = []

    def command(tag):
        started.append(tag)
        return [sys.executable, "-c", "pass"]

    (tmp_path / "archive").mkdir()
    m = manager(tmp_path, command=command)
    monkeypatch.setattr(m, "detect_install", lambda: {"kind": "git", "can_apply": True, "head": "v2.0.0"})
    await m.run_check()
    results = await asyncio.gather(m.start_apply("v2.1.0"), m.start_apply("v2.1.0"), return_exceptions=True)
    await m.wait()
    refused = [r for r in results if isinstance(r, UpdateError)]
    assert [r.code for r in refused] == ["update.busy"] and started == ["v2.1.0"]


def test_every_allowed_uv_builds_studio_without_a_download():
    """A uv outside the range in build-system would load uv_build from PyPI, without a checksum of ours."""
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    allowed = project["tool"]["uv"]["required-version"]
    assert re.fullmatch(r">=[0-9.]+", allowed) and project["build-system"]["requires"] == [f"uv_build{allowed}"]
