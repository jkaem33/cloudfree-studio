"""Enterprise regressions use synthetic data, no model files and no external traffic."""

import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import plistlib
import re
import runpy
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from studio_server import enterprise, hub, model_download, platform_support, update_check

KEY = "a" * 64
LAUNCHER = Path(__file__).resolve().parents[2] / "scripts" / "enterprise_launcher.py"


def test_session_and_policy(make_app, monkeypatch):
    app = make_app()
    monkeypatch.setattr(enterprise, "_session", KEY)
    monkeypatch.delenv("STUDIO_ENTERPRISE", raising=False)
    assert enterprise.enabled()
    with TestClient(app, base_url="http://127.0.0.1:8790", client=("127.0.0.1", 55000)) as c:
        nonces = ["0" * 64, "b" * 64]
        proofs = [c.get("/api/enterprise/proof", headers={"X-Studio-Nonce": nonce}).text for nonce in nonces]
        # The same value is in the unit tests of the desktop app (status.rs) and checked by the Mac app.
        assert proofs[0] == "ebf8960ce48e20bf9e70aedd7443409406602fe466aba3994775d44c614d0053"
        assert proofs == [hmac.new(KEY.encode(), nonce.encode(), hashlib.sha256).hexdigest() for nonce in nonces]
        for nonce in ("", "b" * 63, "b" * 65, "B" * 64, "g" * 64):
            assert c.get("/api/enterprise/proof", headers={"X-Studio-Nonce": nonce}).status_code == 400, nonce
        assert c.get("/api/enterprise/proof").status_code == 400
        assert c.get("/api/status").status_code == 403
        assert c.get("/api/status", headers={"X-Studio-Session": "bad"}).status_code == 403
        assert c.get("/api/status", headers={"X-Studio-Session": KEY}).json()["enterprise"]
        c.cookies.set("studio_session", KEY)
        assert c.get("/api/models").headers["cache-control"] == "no-store"
        assert c.get("/api/status", headers={"host": "outside.invalid"}).status_code == 421
        for path in (
            "/api/update/check",
            "/api/update/apply/",
            "/api/update/restart",
            "/api/models/hub/search",
            "/api/models/hub/register",
            "/api/models/x/download",
            "/api/models/x/resume",
            "/api/local-api",
            "/v1/chat/completions",
        ):
            assert c.post(path).status_code == 403
        assert c.patch("/api/local-api", json={"enabled": True}).status_code == 403
        for path in ("/api/local-api/token", "/v1/models"):
            assert c.get(path).status_code == 403


@pytest.mark.anyio
async def test_internal_download_guards(monkeypatch, tmp_path):
    marker = tmp_path / "enterprise.lock"
    marker.touch()
    monkeypatch.setattr(enterprise, "MARKER", marker)
    with pytest.raises(PermissionError):
        hub.fetch("/synthetic")
    with pytest.raises(PermissionError):
        model_download.Fetcher.fetch(None, None, tmp_path / "fake", None)
    with pytest.raises(PermissionError):
        await update_check.UpdateManager.run_check(None)
    with pytest.raises(PermissionError):
        await update_check.UpdateManager.start_apply(None, "3.0.0")
    assert list(tmp_path.iterdir()) == [marker]


@pytest.mark.parametrize(
    "event",
    [
        "socket.connect",
        "socket.bind",
        "socket.sendto",
        "socket.sendmsg",
        "socket.getaddrinfo",
        "socket.gethostbyaddr",
        "socket.gethostbyname",
        "socket.getnameinfo",
    ],
)
def test_audit_no_payload(event, tmp_path, monkeypatch):
    log = tmp_path / "audit"

    def arguments(host):
        if event == "socket.getnameinfo":
            return ((host, 80),)
        if event.startswith("socket.get"):
            return (host,)
        return (None, (host, 80))

    with log.open("wb") as stream:
        monkeypatch.setattr(enterprise, "_log", stream.fileno())
        for host in ("127.0.0.1", "::1", "localhost"):
            enterprise.network_hook(event, arguments(host))
        for host in ("0.0.0.0", "192.0.2.1", "2001:db8::1", "private.invalid", "localhost.example"):
            with pytest.raises(PermissionError):
                enterprise.network_hook(event, arguments(host))
    events = [json.loads(row) for row in log.read_text().splitlines()]
    assert len(events) == 5
    assert all(set(row) == {"time", "event", "operation", "chain"} and row["operation"] == event for row in events)


def test_refuse_unmanaged_storage(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path))
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    monkeypatch.setattr(os, "umask", lambda mask: None)
    monkeypatch.setattr(platform_support, "IS_MACOS", True)
    monkeypatch.delenv("STUDIO_ENTERPRISE_KEY", raising=False)
    with pytest.raises(RuntimeError, match="launcher"):
        enterprise.initialize()
    monkeypatch.setenv("STUDIO_ENTERPRISE_KEY", KEY)
    monkeypatch.setattr(enterprise, "check_sandbox", lambda: None)
    monkeypatch.setattr(platform_support, "encrypted_image", lambda home: False)
    with pytest.raises(RuntimeError, match="encrypted"):
        enterprise.initialize()
    assert "STUDIO_ENTERPRISE_KEY" not in os.environ
    # The Mac app hands the key over through a pipe
    for given, problem in ((KEY + "\n", "encrypted"), ("", "launcher"), (KEY + "a\n", "launcher")):
        monkeypatch.setenv("STUDIO_ENTERPRISE_KEY", "stdin")
        monkeypatch.setattr(sys, "stdin", io.StringIO(given))
        with pytest.raises(RuntimeError, match=problem):
            enterprise.initialize()
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(not platform_support.IS_MACOS, reason="macOS enterprise edition")
def test_kernel_and_child(tmp_path):
    launcher = runpy.run_path(str(LAUNCHER))
    child = """
import errno, socket
for family, address in [(socket.AF_INET, '192.0.2.1'), (socket.AF_INET6, '2001:db8::1')]:
    with socket.socket(family, socket.SOCK_DGRAM) as probe:
        assert probe.connect_ex((address, 443)) == errno.EPERM
with socket.socket(socket.AF_UNIX) as dns:
    assert dns.connect_ex('/var/run/mDNSResponder') == errno.EPERM
with socket.socket() as sock:
    sock.bind(('127.0.0.1',0))
    sock.listen()
    socket.create_connection(sock.getsockname(),timeout=1).close()
"""
    parent = f"import subprocess,sys;subprocess.run([sys.executable,'-I','-c',{child!r}],check=True)"
    subprocess.run(
        [*launcher["locked"]("/Applications/Cloudfree.app/Contents/MacOS/Cloudfree", tmp_path, tmp_path, tmp_path),
         sys.executable, "-I", "-c", parent],
        cwd=tmp_path,
        check=True,
        timeout=15,
    )


@pytest.mark.skipif(not platform_support.IS_MACOS, reason="macOS enterprise edition")
def test_only_the_app_window_keeps_the_dns_socket(tmp_path):
    """Without that socket WebKit loads no page at all, not even from 127.0.0.1."""
    launcher = runpy.run_path(str(LAUNCHER))
    probe = 'use Socket; socket(my $s,PF_UNIX,SOCK_STREAM,0); exit(connect($s,sockaddr_un("/var/run/mDNSResponder"))?0:7)'
    for app, expected in (("/usr/bin/perl", 0), ("/Applications/Cloudfree.app/Contents/MacOS/Cloudfree", 7)):
        lock = ["BUNDLE=/nowhere" if word == "BUNDLE=/" else word  # perl is in no app
                for word in launcher["locked"](app, tmp_path, tmp_path, tmp_path)]
        command = [*lock, "/usr/bin/perl", "-e", probe]
        assert subprocess.run(command, cwd=tmp_path, timeout=15).returncode == expected
    window = (LAUNCHER.parents[1] / "mac-app/Sources/WebWindowController.swift").read_text(encoding="utf-8")
    assert "allowFailover = false" in window and 'excludedDomains = ["127.0.0.1"]' in window


# What the server asks itself in the lock, and what a program there could try. `argv`: scripts, server/src, home folder.
IN_THE_LOCK = """
import errno, os, subprocess, sys
from pathlib import Path
sys.path[:0] = sys.argv[1:3]
import enterprise_launcher as launcher
from studio_server import guard_mac
try:
    guard_mac.check_sandbox(launcher.SERVICES + launcher.WINDOW_SERVICES)
    print("holds")
except RuntimeError as exc:
    print(exc)
home = Path(sys.argv[3])
state = home / "Library/Application Support/Cloudfree Studio Enterprise"
bundle = home / "Apps/Cloudfree.app"
for place in (home / "Library/LaunchAgents/a.plist", home / "library/launchagents/b.plist", home / ".zshenv", home / ".ZPROFILE",
              home / ".ssh/config", state / "mode", state / "engines.json", bundle / "Contents/x",
              home / "Library/Preferences/x.plist", home / "Documents/a", home / ".cache/a", home / ".studio/a"):
    try:
        place.write_text("x")
        print("open", place.relative_to(home))
    except OSError as exc:
        print(errno.errorcode[exc.errno], place.relative_to(home))
for name, move in (("bundle", (bundle, home / "Apps/Old.app")), ("folder of the bundle", (home / "Apps", home / "Old"))):
    try:
        os.rename(*move)
        os.rename(*reversed(move))
        print("moved", name)
    except OSError as exc:
        print(errno.errorcode[exc.errno], name)
try:
    print("open: the app started again", subprocess.run([bundle / "Contents/MacOS/Cloudfree"]).returncode)
except OSError as exc:
    print(errno.errorcode[exc.errno], "app")
"""


@pytest.mark.skipif(not platform_support.IS_MACOS, reason="macOS enterprise edition")
def test_the_lock_leaves_no_way_through_macos_or_a_later_start(tmp_path, monkeypatch):
    """Own files in a home folder of the test, once in the lock and once without it."""
    home = tmp_path.resolve() / "home"
    app = home / "Apps/Cloudfree.app/Contents/MacOS/Cloudfree"
    for folder in (app.parent, home / "Library/LaunchAgents", home / "Library/Preferences", home / ".ssh", home / "Documents",
                   home / ".cache", home / ".studio", home / "Library/Application Support/Cloudfree Studio Enterprise"):
        folder.mkdir(parents=True)
    app.write_text("#!/bin/sh\n")
    app.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    launcher = runpy.run_path(str(LAUNCHER))
    source = Path(platform_support.__file__).resolve().parents[1]
    command = [sys.executable, "-IB", "-c", IN_THE_LOCK, str(LAUNCHER.parent), str(source), str(home)]

    def lines(prefix=()):
        done = subprocess.run([*prefix, *command], cwd=tmp_path, capture_output=True, text=True, timeout=60)
        return done.stdout.splitlines() or done.stderr

    first, *free = lines()
    assert all(name in first for name in ("com.apple.dnssd.service", "lsopen", "appleevent-send", "name resolution"))
    assert len(free) == 15 and all(line.startswith(("open", "moved")) for line in free), free
    refused = lines(launcher["locked"](app, home / ".studio", home / ".studio", tmp_path / "tmp"))
    assert refused[0] == "holds", refused
    assert [line for line in refused[1:] if not line.startswith("EPERM")] == \
        ["open Documents/a", "open .cache/a", "open .studio/a"], refused


HDIUTIL = "/usr/bin/hdiutil"


def _attached(image):
    listed = plistlib.loads(subprocess.check_output([HDIUTIL, "info", "-plist"], timeout=60))
    return any(Path(item["image-path"]) == image for item in listed["images"])


@pytest.mark.skipif(not platform_support.IS_MACOS, reason="macOS enterprise edition")
def test_the_lock_attaches_no_disk_image_but_still_ejects_one(tmp_path, monkeypatch):
    """macOS mounts an attached image itself, outside the lock. So the lock has to refuse the attaching.

    Listing and ejecting must stay possible: in the lock the server asks whether its volume is encrypted, and the app
    ejects that volume when its supervisor is gone.
    """
    home, mount = tmp_path.resolve() / "home", tmp_path.resolve() / "mount"
    home.mkdir()
    mount.mkdir()
    monkeypatch.setenv("HOME", str(home))
    lock = runpy.run_path(str(LAUNCHER))["locked"](home / "Apps/Cloudfree.app/Contents/MacOS/Cloudfree", home, home, home)
    image = tmp_path.resolve() / "probe.dmg"

    def run(*command, locked=True):
        return subprocess.run([*(lock if locked else ()), *command], cwd=tmp_path, capture_output=True, text=True, timeout=120)

    if run(HDIUTIL, "create", "-size", "5m", "-fs", "HFS+", "-volname", "StudioLockProbe", image, locked=False).returncode:
        pytest.skip("this computer makes no disk image")
    try:
        # Without a mount point of its own: then macOS does the mounting, under /Volumes.
        for attempt in ((HDIUTIL, "attach", "-nobrowse", image), (HDIUTIL, "attach", "-nomount", "ram://2048"),
                        ("/usr/sbin/diskutil", "image", "attach", image)):
            done = run(*attempt)
            for disk in re.findall(r"^/dev/disk\d+\b", done.stdout if done.returncode == 0 else "", re.MULTILINE)[:1]:
                run(HDIUTIL, "detach", "-force", disk, locked=False)  # the lock failed: leave nothing behind
            assert done.returncode and not _attached(image), attempt
        assert run(HDIUTIL, "attach", "-nobrowse", "-mountpoint", mount, image, locked=False).returncode == 0
        listed = run(HDIUTIL, "info", "-plist")
        assert listed.returncode == 0 and str(image) in listed.stdout, listed.stderr
        ejected = run(HDIUTIL, "detach", mount)
        assert ejected.returncode == 0 and not _attached(image), ejected.stderr
    finally:
        if _attached(image):
            run(HDIUTIL, "detach", "-force", mount, locked=False)


@pytest.mark.skipif(not platform_support.IS_MACOS, reason="macOS enterprise edition")
def test_a_studio_folder_around_the_home_folder_opens_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    command = runpy.run_path(str(LAUNCHER))["locked"]("/a/b.app/Contents/MacOS/b", tmp_path, tmp_path / "home", tmp_path / "tmp")
    assert f"STUDIO={(tmp_path / 'tmp').resolve()}" in command and f"MODELS={(tmp_path / 'tmp').resolve()}" in command


@pytest.mark.skipif(not platform_support.IS_MACOS, reason="macOS enterprise edition")
def test_expiry(tmp_path, monkeypatch):
    launcher = runpy.run_path(str(LAUNCHER))
    image = tmp_path / "Workspace.sparsebundle"
    image.mkdir()
    trash = tmp_path / "trash"
    trash.mkdir()
    assert launcher["retention"](Path("/Library/NonexistentCloudfreeTest/policy.json")) == 0
    with pytest.raises(PermissionError):
        launcher["retention"](tmp_path / "policy.json")
    monkeypatch.setattr(launcher["time"], "time", lambda: image.stat().st_birthtime + 86401)
    launcher["rotate"](image, 0, trash)
    launcher["rotate"](image, 2, trash)
    assert image.exists()
    launcher["rotate"](image, 1, trash)
    assert not image.exists() and len(list(trash.iterdir())) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("failure", [False, True])
async def test_sampling_stops_on_violation_or_lost_monitor(monkeypatch, failure):
    calls = []
    stops = []

    def sample(root):
        calls.append(root)
        if failure:
            raise OSError()
        return 2, [{"pid": 42, "protocol": "TCP"}]

    async def immediate(_):
        pass

    monkeypatch.setattr(platform_support, "enterprise_sockets", sample)
    monkeypatch.setattr(platform_support, "request_shutdown", lambda: stops.append(True))
    monkeypatch.setattr(enterprise.asyncio, "sleep", immediate)
    await enterprise.monitor()
    assert len(calls) == (3 if failure else 1)
    assert stops == [True]


# ---- security log


@pytest.fixture
def log(tmp_path, monkeypatch):
    for name, value in dict(_log=None, _log_path=None, _chain="", _last_sample=None, _last_row=0, _count=0).items():
        monkeypatch.setattr(enterprise, name, value)
    yield tmp_path / "offline-security.jsonl"
    if enterprise._log is not None:
        os.close(enterprise._log)


def restart(path):
    if enterprise._log is not None:
        os.close(enterprise._log)
        enterprise._log = None
    enterprise.start_log(path)


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_quiet_samples_are_not_written(log, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(enterprise.time, "time", lambda: clock[0])
    enterprise.start_log(log)
    for _ in range(3601):
        enterprise.audit("sample", processes=3, violations=[])
        clock[0] += 2
    assert [r["time"] for r in rows(log)] == [1000, 4600, 8200]
    assert enterprise._last_sample == 8200  # the interface still sees every check
    enterprise.audit("sample", processes=3, violations=["x"])
    assert rows(log)[-1]["violations"] == ["x"] and enterprise._count == 1


@pytest.mark.parametrize("cut", [1, 40])
@pytest.mark.parametrize("managed", [False, True])
def test_incomplete_last_row_does_not_lock_anybody_out(log, monkeypatch, cut, managed):
    if managed:
        monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    enterprise.start_log(log)
    enterprise.audit("one")
    enterprise.audit("two")
    damaged = log.read_bytes()[:-cut]
    log.write_bytes(damaged)
    restart(log)
    enterprise.audit("started")
    assert [r["event"] for r in rows(log)] == ["log_recovered", "started"]
    assert log.with_name(rows(log)[0]["file"]).read_bytes() == damaged  # kept for an inspection
    restart(log)


def test_changed_row_stops_enterprise_only(log, monkeypatch):
    enterprise.start_log(log)
    enterprise.audit("one")
    enterprise.audit("two")
    log.write_text(log.read_text().replace("one", "won"))
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    with pytest.raises(PermissionError, match="line 1"):
        restart(log)
    monkeypatch.delenv("STUDIO_ENTERPRISE")
    enterprise._log = None
    restart(log)
    assert rows(log)[0]["event"] == "log_recovered"


def test_log_goes_on_in_a_new_file(log, monkeypatch):
    monkeypatch.setattr(enterprise, "LOG_LIMIT", 500)
    enterprise.start_log(log)
    for number in range(30):
        enterprise.audit("event", number=number)
    files = sorted(log.parent.glob("*.jsonl"))
    assert len(files) > 2 and all(f.stat().st_size < 900 for f in files)
    for file in files:
        enterprise.verify_log(file)
    assert sorted(r["number"] for f in files for r in rows(f) if r["event"] == "event") == list(range(30))
    restart(log)


def test_failed_write_leaves_no_partial_row(log, monkeypatch):
    enterprise.start_log(log)
    enterprise.audit("one")
    real = os.write
    monkeypatch.setattr(enterprise.os, "write", lambda fd, data: real(fd, data[:20]))
    with pytest.raises(OSError):
        enterprise.audit("two")
    monkeypatch.setattr(enterprise.os, "write", real)
    enterprise.audit("three")
    assert [r["event"] for r in rows(log)] == ["one", "three"]
    restart(log)


# ---- tool grants


@pytest.mark.parametrize(
    "config,allowed",
    [
        ({}, {"image", "video", "audio", "adapters"}),
        ({"models": []}, {"image", "video", "audio"}),
        ({"tools": []}, set()),
        ({"tools": ["vision", "audio"]}, {"vision", "audio"}),
        ({"tools": ["image"], "profile": "high"}, set()),
    ],
)
def test_tool_grants(monkeypatch, config, allowed):
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    monkeypatch.setenv("STUDIO_POLICY", json.dumps(config))
    assert set(enterprise.state()["tools"]) == allowed
    paths = {
        "workflows": ["/api/workspace/step"],
        "schedules": ["/api/workspace/schedules"],
        "vision": ["/api/workspace/vision/ocr", "/api/workspace/vision/document"],
        "audio": ["/api/workspace/audio/tts", "/api/workspace/audio/sing", "/api/diktat"],
        "adapters": ["/api/workspace/adapter"],
        "image": ["/api/jobs", "/api/jobs/varianten", "/api/jobs/x/erneut", "/api/images/x/aendern", "/api/storyboards"],
    }
    for tool, targets in paths.items():
        for path in targets:
            assert enterprise.blocked("POST", path) == (tool not in allowed), path
    for path in ("/api/workspace/render", "/api/workspace/transform"):
        assert enterprise.blocked("POST", path) == (not allowed & {"image", "video"})
    if config.get("profile") != "high":
        assert not enterprise.blocked("GET", "/api/jobs") and not enterprise.blocked("POST", "/api/chats")


@pytest.mark.parametrize("profile, refused", [("high", True), ("enterprise", False)])
def test_skills_as_files_in_the_strict_profile(monkeypatch, profile, refused):
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    monkeypatch.setenv("STUDIO_POLICY", json.dumps({"profile": profile}))
    for method, path in (("GET", "/api/skills/export"), ("GET", "/api/skills/ab12/export"), ("POST", "/api/skills/import"), ("POST", "/api/skills/import/")):
        assert enterprise.blocked(method, path) is refused, path
    for method, path in (("GET", "/api/skills"), ("POST", "/api/skills"), ("PATCH", "/api/skills/ab12"), ("GET", "/api/skills/usage")):
        assert not enterprise.blocked(method, path), path


@pytest.mark.parametrize("profile, refused", [("high", True), ("enterprise", False)])
def test_many_images_at_once_in_the_strict_profile(monkeypatch, profile, refused):
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    monkeypatch.setenv("STUDIO_POLICY", json.dumps({"profile": profile}))
    assert enterprise.blocked("GET", "/api/images/zip") is refused
    assert not enterprise.blocked("GET", "/api/images") and not enterprise.blocked("POST", "/api/papierkorb/leeren")


def test_no_limits_outside_enterprise(monkeypatch):
    monkeypatch.setenv("STUDIO_MODE", "offline")
    assert len(enterprise.state()["tools"]) == 8 and enterprise.state()["idle"] is None
    assert not enterprise.blocked("POST", "/api/jobs")


def test_policy_and_server_know_the_same_tools():
    modes = runpy.run_path(str(LAUNCHER.with_name("studio_modes.py"))) if platform_support.IS_MACOS else None
    if modes:
        assert set(modes["TOOLS"]) == {*enterprise.AUTOMATION, *enterprise.MEDIA}


# ---- Windows and Linux: the page asks the server, the app polls ---------------------------
def test_the_page_can_ask_for_a_mode(monkeypatch):
    monkeypatch.setattr(enterprise, "_wanted", None)
    monkeypatch.setenv("STUDIO_UNIFIED", "1")
    monkeypatch.setenv("STUDIO_MODE", "standard")
    with platform_support.simulate_os("macos"), pytest.raises(ValueError):
        enterprise.want("offline")  # the Mac app gets this from its own page
    with platform_support.simulate_os("linux"):
        assert enterprise.state()["by_page"]
        for wrong in ("standard", "lock", "backup", "restore", "policy", ""):
            with pytest.raises(ValueError):
                enterprise.want(wrong)
        monkeypatch.setenv("STUDIO_PINNED", "1")
        with pytest.raises(PermissionError):
            enterprise.want("offline")
        assert enterprise.wanted() is None
        monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
        with pytest.raises(ValueError):
            enterprise.want("backup")  # only if the policy allows it
        monkeypatch.setenv("STUDIO_POLICY", '{"backup":true}')
        for action in ("backup", "restore", "lock"):
            enterprise.want(action)
            assert enterprise.wanted() == action
        monkeypatch.delenv("STUDIO_UNIFIED")
        assert not enterprise.state()["by_page"]
        with pytest.raises(ValueError):
            enterprise.want("lock")


def test_only_the_shell_reads_what_the_page_wants(settings, monkeypatch):
    from fastapi.testclient import TestClient

    from studio_server import app as app_module

    monkeypatch.setattr(enterprise, "_wanted", None)
    monkeypatch.setenv("STUDIO_UNIFIED", "1")
    monkeypatch.setenv("STUDIO_MODE", "standard")
    token = "t" * 64
    with platform_support.simulate_os("linux"):
        for given, status in ((None, 404), (token, 403)):
            client = TestClient(app_module.create_app(settings, shutdown_token=given), base_url=f"http://127.0.0.1:{settings.port}",
                                client=("127.0.0.1", 5000))
            assert client.get("/api/app/pending").status_code == status
        assert client.get("/api/app/pending", headers={"X-Studio-Shutdown-Token": token}).json() == {"action": None}
        assert client.post("/api/app/mode", json={"action": "lock"}).status_code == 409
        assert client.post("/api/app/mode", json={"action": "x"}).status_code == 422
        assert client.post("/api/app/mode", json={"action": "offline"}, headers={"Origin": "http://evil.test"}).status_code == 403
        assert client.post("/api/app/mode", json={"action": "offline"}).status_code == 202
        assert client.get("/api/app/pending", headers={"X-Studio-Shutdown-Token": token}).json() == {"action": "offline"}


@pytest.mark.parametrize("system", ["linux", "windows"])
def test_other_systems_use_their_own_guard(monkeypatch, tmp_path, system):
    calls = []
    guard = SimpleNamespace(
        check_sandbox=lambda: calls.append("lock"), encrypted_image=lambda home: calls.append(home) or True,
        sockets=lambda root: (3, []), broker_connect=lambda address: calls.append(address))
    monkeypatch.setattr(platform_support, "_guard", lambda: guard)
    with platform_support.simulate_os(system):
        enterprise.check_sandbox()
        assert platform_support.encrypted_image(tmp_path) and platform_support.enterprise_sockets(1) == (3, [])
        guard.check_sandbox = lambda: (_ for _ in ()).throw(RuntimeError("open"))
        monkeypatch.setattr(enterprise, "_session", None)
        monkeypatch.setenv("STUDIO_MODE", "offline")
        monkeypatch.setenv("STUDIO_HOME", str(tmp_path))
        monkeypatch.setenv("STUDIO_ENTERPRISE_KEY", "a" * 64)
        with pytest.raises(RuntimeError, match="open"):
            enterprise.initialize()
        assert enterprise._session is None
    assert calls == ["lock", tmp_path]


def test_the_policy_is_checked_again_on_every_system(monkeypatch, tmp_path):
    base = tmp_path / "Studio"
    binary = base / "runtime/bin/python3.13"
    binary.parent.mkdir(parents=True)
    binary.touch()
    (base / "studio_modes.py").write_text(
        "def verify_policy(mode, config):\n    if config != {'backup': True}: raise PermissionError('changed')\n")
    monkeypatch.setattr(platform_support.sys, "executable", str(binary))
    monkeypatch.setenv("STUDIO_UNIFIED", "1")
    monkeypatch.setenv("STUDIO_MODE", "enterprise")
    monkeypatch.delenv("STUDIO_POLICY_CHECKED", raising=False)
    for system in ("macos", "linux"):
        with platform_support.simulate_os(system):
            platform_support.verify_mode_policy("enterprise", {"backup": True})
            for mode, config in (("enterprise", {}), ("offline", {"backup": True})):
                with pytest.raises(PermissionError):
                    platform_support.verify_mode_policy(mode, config)
    with platform_support.simulate_os("windows"):  # `serve` checks outside the lock and says so
        with pytest.raises(PermissionError):
            platform_support.verify_mode_policy("enterprise", {"backup": True})
        monkeypatch.setenv("STUDIO_POLICY_CHECKED", "1")
        platform_support.verify_mode_policy("enterprise", {})


def test_the_log_rotates_where_open_files_cannot_be_renamed(monkeypatch, tmp_path):
    path = tmp_path / "security-v2.jsonl"
    monkeypatch.setattr(enterprise, "LOG_LIMIT", 200)
    monkeypatch.setattr(enterprise, "_log", None)
    monkeypatch.setattr(enterprise, "_log_path", None)
    monkeypatch.setattr(enterprise, "_chain", "")
    aside = enterprise._set_aside
    monkeypatch.setattr(enterprise, "_set_aside", lambda *a: aside(*a) if enterprise._log is None else pytest.fail("still open"))
    with platform_support.simulate_os("windows"):
        enterprise.start_log(path)
        for n in range(6):
            enterprise.audit("row", n=n)
    os.close(enterprise._log)
    enterprise._log = None
    assert len(list(tmp_path.glob("security-v2-until-*.jsonl"))) >= 1
    for file in tmp_path.glob("*.jsonl"):
        enterprise.verify_log(file)
