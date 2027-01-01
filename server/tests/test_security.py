"""Only on this Mac: host/origin check, security headers, offline, integrity, network self-test."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from pathlib import Path, PureWindowsPath

import pytest
from fastapi.testclient import TestClient

import studio_server
from studio_server import engine as engine_mod
from studio_server import enterprise, security
from studio_server.engine import PRESETS, DrawThingsEngine, build_argv, offline_violation
from studio_server.integrity import ModelManifest, sha256_file
from studio_server.netwatch import NetWatch, Socket, classify, is_loopback, parse_lsof
from studio_server.security import CONTENT_SECURITY_POLICY, BindError, check_bind_host

from conftest import PNG, wait_for

pytestmark = pytest.mark.anyio


def local(app, host: str = "localhost:8790", client=("127.0.0.1", 50000)) -> TestClient:
    return TestClient(app, base_url=f"http://{host}", client=client)


# ---- Host and client --------------------------------------------------------

@pytest.mark.parametrize("host", ["localhost:8790", "127.0.0.1:8790", "[::1]:8790", "LOCALHOST:8790"])
def test_local_hosts_are_allowed(make_app, host):
    with local(make_app(), host) as c:
        assert c.get("/api/status").status_code == 200


@pytest.mark.parametrize(
    "host",
    ["evil.example:8790", "localhost:8791", "localhost", "192.168.1.20:8790", "studio.local:8790",
     "localhost.evil.example:8790", "127.0.0.1.nip.io:8790"],
)
def test_dns_rebinding_and_foreign_hosts_are_blocked(make_app, host):
    with local(make_app(), host) as c:
        r = c.get("/api/status")
        assert r.status_code == 421
        assert "nur unter http://localhost:8790" in r.json()["detail"]
        # media and the interface too
        assert c.get("/media/x.png").status_code == 421
        page = c.get("/")
        assert page.status_code == 421 and page.headers["content-type"].startswith("text/plain")


def test_missing_host_header_is_blocked(client):
    r = client.get("/api/status", headers={"host": ""})
    assert r.status_code == 421


def test_non_loopback_client_is_blocked(make_app):
    with local(make_app(), client=("192.168.1.50", 50000)) as c:
        r = c.get("/api/status")
    assert r.status_code == 403
    assert r.json()["detail"] == "Cloudfree Studio ist nur auf diesem Computer erreichbar."


@pytest.mark.parametrize("value,ok", [("127.0.0.1", True), ("::1", True), ("[::1]", True), ("localhost", True),
                                      ("0.0.0.0", False), ("::", False), ("192.168.1.20", False), ("", False)])
def test_bind_host_must_be_loopback(value, ok):
    if ok:
        assert check_bind_host(value) in ("127.0.0.1", "::1", "localhost")
    else:
        with pytest.raises(BindError):
            check_bind_host(value)


def test_default_bind_is_loopback(monkeypatch, tmp_path):
    from studio_server.config import load_settings

    monkeypatch.delenv("STUDIO_HOST", raising=False)
    assert load_settings(home=tmp_path).host == "127.0.0.1"


# ---- Origin and Sec-Fetch-Site ------------------------------------------------

def test_origin_check_on_state_changes(client):
    bad = ["http://evil.example", "null", "http://localhost:3000", "https://localhost:8790",
           "http://127.0.0.1:8790", "http://localhost:8790.evil.example"]
    for origin in bad:
        r = client.post("/api/chats", json={}, headers={"Origin": origin})
        assert r.status_code == 403, origin
        assert r.json()["detail"] == "Anfrage von fremder Herkunft abgelehnt."
    assert client.post("/api/chats", json={}, headers={"Origin": "http://localhost:8790"}).status_code == 201
    # allowed without Origin and without Sec-Fetch-Site (e.g. curl on the Mac)
    assert client.post("/api/chats", json={}).status_code == 201
    # DELETE and PATCH likewise
    chat = client.post("/api/chats", json={}).json()
    assert client.delete(f"/api/chats/{chat['id']}", headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.patch(f"/api/chats/{chat['id']}", json={"title": "x"},
                        headers={"Origin": "http://evil.example"}).status_code == 403


def test_origin_must_match_the_host_used(make_app):
    with local(make_app(), "127.0.0.1:8790") as c:
        assert c.post("/api/chats", json={}, headers={"Origin": "http://127.0.0.1:8790"}).status_code == 201
        assert c.post("/api/chats", json={}, headers={"Origin": "http://localhost:8790"}).status_code == 403


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_foreign_sites_cannot_read_or_embed(client, settings, site):
    image = client.app.state.studio.images.save(
        PNG, {"prompt": "p", "seed": 1, "preset": "entwurf", "width": 1216, "height": 896}, "B-0001"
    )
    assert client.get(image["url"]).status_code == 200
    headers = {"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"}
    assert client.get(image["url"], headers=headers).status_code == 403
    assert client.get("/api/status", headers={"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "cors"}).status_code == 403
    r = client.post("/api/chats", json={}, headers={"Sec-Fetch-Site": site})
    assert r.status_code == 403
    # Embedding a page (iframe) or loading it by script does not work either
    assert client.get("/", headers={"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "navigate",
                                    "Sec-Fetch-Dest": "iframe"}).status_code == 403


def test_top_level_navigation_from_elsewhere_shows_the_app(client):
    r = client.get("/bild", headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate",
                                     "Sec-Fetch-Dest": "document"})
    assert r.status_code in (200, 503)  # 503: the interface is not built in the test
    # but not on the API
    r = client.get("/api/status", headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate",
                                           "Sec-Fetch-Dest": "document"})
    assert r.status_code == 403


def test_same_origin_and_direct_requests_pass(client):
    for site in ("same-origin", "none"):
        assert client.get("/api/status", headers={"Sec-Fetch-Site": site}).status_code == 200
        assert client.post("/api/chats", json={}, headers={"Sec-Fetch-Site": site,
                                                           "Origin": "http://localhost:8790"}).status_code == 201


# ---- Sicherheits-Header ---------------------------------------------------------

def _assert_security_headers(r):
    h = r.headers
    assert h["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert "default-src 'self'" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff"
    assert h["cross-origin-resource-policy"] == "same-origin"
    assert h["referrer-policy"] == "no-referrer"
    assert h["x-frame-options"] == "DENY"
    assert h["x-dns-prefetch-control"] == "off"


def test_security_headers_on_every_response(client, settings):
    settings.static_dir.mkdir(parents=True, exist_ok=True)
    (settings.static_dir / "index.html").write_text("<!doctype html><title>Studio</title>")
    studio = client.app.state.studio
    saved = studio.images.save(PNG, {"prompt": "p", "seed": 1, "preset": "entwurf", "width": 1216,
                                     "height": 896}, "B-0001")
    for path in ("/api/status", "/", "/bild", saved["url"], "/api/gibtsnicht"):
        _assert_security_headers(client.get(path))
    _assert_security_headers(client.post("/api/chats", json={}, headers={"Origin": "http://evil.example"}))
    with local(client.app, "evil.example:8790") as c:
        _assert_security_headers(c.get("/api/status"))
    with client.stream("GET", "/api/events") as r:
        _assert_security_headers(r)


# ---- Addresses of the interface ----------------------------------------------------

NAVIGATION = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}


@pytest.mark.parametrize("path", [
    "/%5C%5Chost%5Cshare%5Cx", "///host/share/x", "/C:/x", "/%5C%5C%3F%5CUNC%5Chost%5Cshare%5Cx", "/assets/%5C%5Chost%5Cx",
    "/assets//host/x", "/%2E%2E/%2E%2E/x", "/assets/%2E%2E%5Cx", "/index.html%3A%3A$DATA",
])
def test_an_address_never_leads_outside_the_interface_folder(client, settings, path):
    """On Windows, looking for a network path would already connect to a host that a web page chose."""
    looked_at = []

    class Folder(PureWindowsPath):
        def resolve(self):
            looked_at.append(str(self))
            return self

        def is_file(self):
            looked_at.append(str(self))
            return False

    object.__setattr__(settings, "static_dir", Folder("C:/Studio/static"))
    assert client.get(f"http://localhost:8790{path}", headers=NAVIGATION).status_code == 503  # the interface is not built
    assert set(looked_at) == {"C:\\Studio\\static", "C:\\Studio\\static\\index.html"}


def test_files_of_the_interface_are_delivered(client, settings):
    (settings.static_dir / "assets").mkdir(parents=True)
    (settings.static_dir / "index.html").write_text("PAGE")
    (settings.static_dir / "assets" / "a-1.js").write_text("SCRIPT")
    (settings.static_dir.parent / "outside.txt").write_text("OUTSIDE")
    assert client.get("/assets/a-1.js").text == "SCRIPT"
    assert "immutable" in client.get("/assets/a-1.js").headers["cache-control"]
    for path in ("/", "/bild", "/assets", "/assets/", "/%2E%2E/outside.txt", f"/{settings.static_dir.parent}/outside.txt"):
        assert client.get(f"http://localhost:8790{path}").text == "PAGE", path


# ---- Requests no browser sends, floods and limits -----------------------------------

@pytest.mark.parametrize("name,values", [("Host", ("evil.example", "localhost:8790")), ("Host", ("localhost:8790",) * 2),
                                         ("Origin", ("http://evil.example", "http://localhost:8790"))])
def test_repeated_host_or_origin_is_refused(client, name, values):
    headers = [*([] if name == "Host" else [("Host", "localhost:8790")]), *((name, value) for value in values)]
    r = client.post("/api/chats", json={}, headers=headers)
    assert r.status_code == 400 and r.json()["detail"] == "Ungültige Anfrage."


def test_refused_requests_share_a_row_of_the_security_log(client, monkeypatch):
    rows, clock = [], [1000.0]
    monkeypatch.setattr(enterprise, "_session", "k" * 64)
    monkeypatch.setattr(enterprise, "audit", lambda event, **details: rows.append((event, details)))
    monkeypatch.setattr(security.time, "monotonic", lambda: clock[0])
    image = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"}
    for _ in range(50):
        assert client.get("/media/x.png", headers=image).status_code == 403
    assert rows == [("access_denied", {"count": 1})]
    clock[0] += security.DENIED_ROW_SECONDS
    client.get("/media/x.png", headers=image)
    assert rows[1:] == [("access_denied", {"count": 50})]  # nothing is lost, only combined


@pytest.mark.parametrize("path", ["/api/videos/file", "/api/videos/music", "/api/videos/cut", "/api/chat-import"])
def test_large_uploads_say_how_large_they_are(client, path):
    """Without a length the whole body would be collected in memory first."""
    assert client.post(path, content=iter([b"x", b"x"])).status_code == 411
    assert client.post(path, content=b"x").status_code != 411


def test_only_a_model_file_may_be_huge():
    assert security.body_limit("/api/models/import/some-model/0") == 2**42
    for path in ("/api/models/import/license", "/api/models/import/download", "/api/models/import/a/0/x"):
        assert security.body_limit(path) == security.BODY_LIMIT, path


# ---- No login any more --------------------------------------------------------------

def test_no_login_no_cookie_no_secret_files(client, settings):
    for path in ("/api/session",):
        assert client.get(path).status_code == 404
    for path in ("/api/login", "/api/logout"):
        assert client.post(path, json={"code": "ABCD-EFGH"}).status_code in (404, 405)
    r = client.get("/api/status")
    assert "set-cookie" not in r.headers
    assert not (settings.daten_dir / "zugangscode.txt").exists()
    assert not (settings.daten_dir / "sitzungsschluessel.txt").exists()


def test_old_secret_files_stay_untouched(make_app, settings):
    settings.daten_dir.mkdir(parents=True, exist_ok=True)
    code = settings.daten_dir / "zugangscode.txt"
    key = settings.daten_dir / "sitzungsschluessel.txt"
    code.write_text("ALTCODE1\n")
    key.write_text("x" * 64 + "\n")
    before = (code.stat().st_mtime_ns, key.stat().st_mtime_ns)
    with local(make_app()) as c:
        assert c.get("/api/status").status_code == 200
    assert code.read_text() == "ALTCODE1\n" and key.read_text() == "x" * 64 + "\n"
    assert (code.stat().st_mtime_ns, key.stat().st_mtime_ns) == before


# ---- Offline ------------------------------------------------------------------------

def test_offline_environment_is_enforced(monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    studio_server.enforce_offline_env()
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        assert os.environ[key] == "1"


def test_offline_environment_is_set_on_import():
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if not k.startswith(("HF_", "TRANSFORMERS_"))}
    out = subprocess.run(
        [sys.executable, "-c", "import os, studio_server; print(os.environ['HF_HUB_OFFLINE'], "
                               "os.environ['TRANSFORMERS_OFFLINE'])"],
        capture_output=True, text=True, env=env, check=True,
    ).stdout.split()
    assert out == ["1", "1"]


FORBIDDEN = ("--cloud-compute", "--remote", "--remote-url", "--api-key", "--cloud-api-base-url", "--download-missing")


@pytest.mark.parametrize("preset", list(PRESETS))
def test_engine_argv_never_leaves_the_mac(tmp_path, preset):
    for neg in (None, tmp_path / "neg.txt"):
        argv = build_argv(binary=tmp_path / "cli", models_dir=tmp_path, preset=preset, width=1216, height=896,
                          seed=7, prompt_file=tmp_path / "p.txt", negative_prompt_file=neg, output=tmp_path / "o.png")
        assert not any(a.split("=", 1)[0].startswith(("--remote", "--cloud")) for a in argv)
        assert not set(FORBIDDEN) & set(argv)
        assert {"--local", "--offline", "--no-download-missing"} <= set(argv)
        assert offline_violation(argv) is None


def test_every_engine_command_is_offline(settings, fake_engine):
    eng = fake_engine.make(settings.arbeit_dir)
    for preset in PRESETS:
        argv = eng.build_command(preset=preset, width=1216, height=896, seed=1, prompt_file=Path("p"),
                                 negative_prompt_file=None, output=Path("o.png"))
        assert offline_violation(argv) is None
        assert not set(FORBIDDEN) & set(argv)


@pytest.mark.parametrize("extra", [["--cloud-compute"], ["--remote"], ["--remote-url", "10.0.0.2"],
                                   ["--api-key=abc"], ["--download-missing"]])
def test_offline_violation_detects_network_options(extra):
    argv = ["cli", "generate", "--local", "--offline", "--no-download-missing", *extra]
    assert offline_violation(argv)


def test_offline_violation_needs_offline_flags():
    assert "--offline" in offline_violation(["cli", "generate", "--local", "--no-download-missing"])


async def test_engine_refuses_to_start_a_networked_command(settings, fake_engine):
    eng = fake_engine.make(settings.arbeit_dir)
    original = eng.build_command

    def networked(**kw):
        return original(**kw) + ["--cloud-compute"]

    eng.build_command = networked
    with pytest.raises(engine_mod.EngineError, match="nicht offline"):
        await eng.generate(preset="entwurf", prompt="p", negative_prompt="", width=1216, height=896, seed=1)
    assert fake_engine.calls == []


# ---- Engine integrity ------------------------------------------------------------

def test_engine_sha256_matches(settings, fake_engine):
    expected = hashlib.sha256(fake_engine.binary.read_bytes()).hexdigest()
    eng = DrawThingsEngine(binary=fake_engine.binary, models_dir=fake_engine.models_dir, work_dir=settings.arbeit_dir,
                           model_sizes={}, cli_temp_dir=None, side_effect_dir=fake_engine.side_effect,
                           expected_sha256=expected)
    assert eng.binary_integrity()["state"] == "ok"
    assert eng.check().ready


def test_engine_sha256_mismatch_blocks_images(make_app, settings, fake_engine):
    eng = DrawThingsEngine(binary=fake_engine.binary, models_dir=fake_engine.models_dir, work_dir=settings.arbeit_dir,
                           model_sizes={}, cli_temp_dir=None, side_effect_dir=fake_engine.side_effect,
                           expected_sha256="0" * 64)
    with local(make_app(engine=eng)) as c:
        status = c.get("/api/status").json()
        assert status["engine"]["ready"] is False
        assert "nicht die Fassung, die für Studio geprüft ist" in status["engine"]["detail"]
        assert status["security"]["integrity"]["engine"]["state"] == "abweichend"
        r = c.post("/api/jobs", json={"prompt": "Ein Haus"})
        job = r.json()
        time.sleep(0.3)
        job = c.get(f"/api/jobs/{job['id']}").json()
        assert job["state"] != "fertig"
    assert fake_engine.calls == []


def test_engine_sha256_is_rechecked_after_replacement(settings, fake_engine):
    expected = hashlib.sha256(fake_engine.binary.read_bytes()).hexdigest()
    eng = DrawThingsEngine(binary=fake_engine.binary, models_dir=fake_engine.models_dir, work_dir=settings.arbeit_dir,
                           model_sizes={}, cli_temp_dir=None, side_effect_dir=fake_engine.side_effect,
                           expected_sha256=expected)
    assert eng.binary_integrity()["state"] == "ok"
    fake_engine.binary.write_text(fake_engine.binary.read_text() + "\n# verändert\n")
    assert eng.binary_integrity()["state"] == "abweichend"
    assert not eng.check().ready


def test_default_engine_hash_is_the_checked_release():
    assert engine_mod.ENGINE_SHA256.startswith("6e29cdde") and engine_mod.ENGINE_SHA256.endswith("cc2b3")
    assert len(engine_mod.ENGINE_SHA256) == 64


# ---- Model manifest -------------------------------------------------------------------

def _manifest(tmp_path, pause=lambda: False):
    models = tmp_path / "modelle"
    (models / "drawthings").mkdir(parents=True)
    (models / "Qwen" / ".cache").mkdir(parents=True)
    (models / "drawthings" / "a.ckpt").write_bytes(b"A" * 1000)
    (models / "Qwen" / "model.safetensors").write_bytes(b"B" * 2000)
    (models / "Qwen" / "config.json").write_text("{}")  # no weights: not in the manifest
    (models / "Qwen" / ".cache" / "x.safetensors").write_bytes(b"C")  # hidden: skipped
    m = ModelManifest(tmp_path / "daten" / "modell-manifest.json", [models / "drawthings", models],
                      base=tmp_path, should_pause=pause)
    return m, models


async def _drain(m: ModelManifest):
    task = asyncio.create_task(m.run())
    try:
        for _ in range(200):
            await asyncio.sleep(0.01)
            if not m.pending and not m.running:
                break
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def test_manifest_records_size_and_checksum(tmp_path):
    m, models = _manifest(tmp_path)
    m.quick_check()
    assert m.view()["state"] == "prueft" and m.view()["pending"] == 2
    await _drain(m)
    data = json.loads(m.manifest_file.read_text())
    assert set(data["files"]) == {"modelle/drawthings/a.ckpt", "modelle/Qwen/model.safetensors"}
    entry = data["files"]["modelle/drawthings/a.ckpt"]
    assert entry["size"] == 1000 and entry["sha256"] == hashlib.sha256(b"A" * 1000).hexdigest()
    assert m.view()["state"] == "ok" and m.view()["files"] == 2


async def test_manifest_detects_changes(tmp_path):
    m, models = _manifest(tmp_path)
    m.quick_check()
    await _drain(m)
    # same size, different content
    f = models / "drawthings" / "a.ckpt"
    f.write_bytes(b"X" * 1000)
    os.utime(f, ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
    (models / "Qwen" / "model.safetensors").write_bytes(b"B" * 10)

    m2 = ModelManifest(m.manifest_file, m.roots, base=tmp_path)
    m2.quick_check()
    await _drain(m2)
    problems = {p["file"]: p["problem"] for p in m2.view()["problems"]}
    assert problems == {"modelle/drawthings/a.ckpt": "Prüfsumme weicht ab",
                        "modelle/Qwen/model.safetensors": "Größe weicht ab"}
    assert m2.view()["state"] == "abweichend"

    (models / "Qwen" / "model.safetensors").unlink()
    m3 = ModelManifest(m.manifest_file, m.roots, base=tmp_path)
    m3.quick_check()
    assert {"file": "modelle/Qwen/model.safetensors", "problem": "fehlt"} in m3.view()["problems"]

    # accept the current state: findings gone, recorded again
    m3.accept_current()
    await _drain(m3)
    assert m3.view()["state"] == "ok" and m3.view()["files"] == 1


async def test_full_check_rehashes_everything(tmp_path):
    m, models = _manifest(tmp_path)
    m.quick_check()
    await _drain(m)
    assert m.request_full_check()
    assert m.view()["pending"] == 2
    await _drain(m)
    assert m.view()["state"] == "ok" and m.view()["last_full_check"]


async def test_manifest_pauses_while_workbench_is_busy(tmp_path):
    busy = {"on": True}
    m, _ = _manifest(tmp_path, pause=lambda: busy["on"])
    m.quick_check()
    task = asyncio.create_task(m.run())
    await asyncio.sleep(0.2)
    assert m.view()["files"] == 0  # nothing hashed while the workbench is taken
    busy["on"] = False
    for _ in range(300):
        await asyncio.sleep(0.01)
        if m.view()["files"] == 2:
            break
    assert m.view()["files"] == 2
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


def test_corrupt_manifest_is_set_aside(tmp_path):
    f = tmp_path / "daten" / "modell-manifest.json"
    f.parent.mkdir(parents=True)
    f.write_text("{kaputt")
    m = ModelManifest(f, [], base=tmp_path)
    assert m.entries == {}
    assert list(f.parent.glob("modell-manifest.json.defekt-*"))


def test_sha256_file_matches_hashlib(tmp_path):
    f = tmp_path / "x.bin"
    f.write_bytes(os.urandom(3 * 1024 * 1024 + 7))
    assert sha256_file(f) == hashlib.sha256(f.read_bytes()).hexdigest()


def test_security_api(client):
    r = client.get("/api/sicherheit")
    assert r.status_code == 200
    body = r.json()
    assert body["bind"] == "loopback"
    assert body["network"]["state"] in ("ungeprueft", "nicht_verfuegbar")
    assert body["integrity"]["models"]["state"] in ("prueft", "ok")
    r = client.post("/api/sicherheit/modelle/pruefen", headers={"Origin": "http://localhost:8790"})
    assert r.status_code in (202, 409)
    wait_for(lambda: client.get("/api/sicherheit").json()["integrity"]["models"]["state"] == "ok")
    assert client.get("/api/status").json()["security"]["integrity"]["models"]["files"] == 3  # Fake-Modelle


# ---- Network self-test ------------------------------------------------------------

LSOF_SAMPLE = """p4242
cpython3.13
f7
PTCP
n127.0.0.1:8790
TST=LISTEN
f9
PTCP
n127.0.0.1:8790->127.0.0.1:51000
TST=ESTABLISHED
f10
PTCP
n[::1]:8790->[::1]:51001
TST=ESTABLISHED
p4300
cdraw-things-cli
f12
PTCP
n192.168.1.20:50123->17.253.144.10:443
TST=ESTABLISHED
f13
PUDP
n*:5353
"""


def test_parse_and_classify_lsof():
    sockets = parse_lsof(LSOF_SAMPLE)
    assert len(sockets) == 5
    assert sockets[0] == Socket(4242, "python3.13", "TCP", "127.0.0.1:8790", "LISTEN")
    findings = classify(sockets)
    assert [(f.kind, f.command, f.address) for f in findings] == [
        ("verbindung", "draw-things-cli", "17.253.144.10:443"),
        ("offen", "draw-things-cli", "*:5353"),
    ]


def test_lsof_without_the_line_for_the_file():
    """Newer versions print it only when asked: each socket still counts, not only the last one."""
    sample = "".join(line + "\n" for line in LSOF_SAMPLE.splitlines() if not line.startswith("f"))
    assert parse_lsof(sample) == parse_lsof(LSOF_SAMPLE)


def test_loopback_detection():
    for host in ("127.0.0.1", "127.8.8.8", "::1", "localhost", "::ffff:127.0.0.1"):
        assert is_loopback(host)
    for host in ("*", "0.0.0.0", "192.168.1.2", "::", "17.0.0.1", "fe80::1"):
        assert not is_loopback(host)


def test_listening_on_all_interfaces_is_a_finding():
    assert classify([Socket(1, "python", "TCP", "*:8790", "LISTEN")])[0].kind == "offen"


async def test_netwatch_checks_during_render_and_chat(tmp_path):
    holder = {"kind": None}
    pid_file = tmp_path / "engine.pid"
    seen: list[list[int]] = []
    answers = {"bild": [], "text": []}

    def sampler(pids):
        seen.append(pids)
        return answers[holder["kind"]]

    nw = NetWatch(holder_kind=lambda: holder["kind"], engine_pid_file=lambda: pid_file, own_pid=100,
                  sampler=sampler, available=True, group_members=lambda pgid: [pgid, pgid + 1])
    assert nw.view()["state"] == "ungeprueft"

    holder["kind"] = "bild"
    pid_file.write_text(json.dumps({"pid": 500}))
    await nw.step()
    await nw.step()
    assert nw.view()["active"] is True
    assert seen[-1] == [100, 500, 501]
    holder["kind"] = None
    await nw.step()
    view = nw.view()
    assert view["state"] == "sauber" and view["active"] is False
    assert view["render"]["clean"] is True and view["render"]["samples"] == 2

    holder["kind"] = "text"
    answers["text"] = [Socket(100, "python3.13", "TCP", "10.0.0.5:50000->140.82.112.3:443", "ESTABLISHED")]
    await nw.step()
    assert seen[-1] == [100]  # for the chat only the own process
    holder["kind"] = None
    await nw.step()
    view = nw.view()
    assert view["state"] == "verkehr"
    assert view["chat"]["clean"] is False
    assert view["chat"]["findings"][0]["address"] == "140.82.112.3:443"
    assert view["render"]["clean"] is True


def test_netwatch_without_lsof_reports_unavailable():
    nw = NetWatch(holder_kind=lambda: None, engine_pid_file=lambda: None, available=False)
    assert nw.view()["state"] == "nicht_verfuegbar"


def test_real_lsof_sees_no_external_sockets_in_this_process():
    """A real probe on the test process: no connections to the outside."""
    from studio_server.netwatch import lsof_available, lsof_sampler

    if not lsof_available():
        pytest.skip("lsof fehlt")
    sockets = lsof_sampler([os.getpid()])
    assert [f for f in classify(sockets) if f.kind == "verbindung"] == []


# ---- Package 5: update check and local API keep the offline promise --------------------------

def test_status_reports_version_update_and_local_api_without_network(client):
    s = client.get("/api/status").json()
    assert s["version"] and s["update"] == {"apply": "idle", "locked": False, "remind": False, "news": None}
    assert s["local_api"] == {"enabled": False, "active": 0}
    assert s["security"]["network"]["update_active"] is False


def test_csp_still_forbids_browser_connections_elsewhere(client):
    csp = client.get("/api/status").headers["content-security-policy"]
    assert "connect-src 'self'" in csp and "api.github.com" not in csp


def test_v1_paths_never_serve_the_interface(client, settings):
    settings.static_dir.mkdir(parents=True, exist_ok=True)
    (settings.static_dir / "index.html").write_text("<html>UI</html>")
    for path in ("/v1", "/v1/", "/v1/models", "/v1/chat/completions"):
        r = client.get(path)
        assert r.status_code == 404 and "UI" not in r.text and r.json()["error"]["code"] == "not_enabled", path


def test_answers_with_content_leave_no_copy_in_the_browser_cache(client):
    chat = client.post("/api/chats", json={"temporary": True}).json()
    for path in ("/api/chats", f"/api/chats/{chat['id']}", "/api/einstellungen"):
        assert client.get(path).headers.get_list("cache-control") == ["no-store"], path
