"""Zugang: lokal, Heimnetz, DNS-Rebinding, Login-Bremse, Origin-Prüfung."""

import stat

from fastapi.testclient import TestClient

from studio_server.auth import CODE_ALPHABET, host_name, is_local_request, normalize_code

from conftest import lan_client


class AuthClock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


def code_of(app) -> str:
    return app.state.studio.auth.code


def test_code_file_created_with_mode_600(make_app, settings):
    app = make_app()
    code = code_of(app)
    assert len(code) == 8 and all(c in CODE_ALPHABET for c in code)
    for bad in "0O1lI":
        assert bad not in CODE_ALPHABET
    mode = stat.S_IMODE(settings.code_file.stat().st_mode)
    assert mode == 0o600
    # beim nächsten Start derselbe Code
    assert code_of(make_app()) == code


def test_local_needs_no_code(client):
    assert client.get("/api/session").json() == {"local": True, "authenticated": True}
    assert client.get("/api/status").status_code == 200


def test_local_ipv6_and_127_hosts(make_app):
    app = make_app()
    for base in ("http://127.0.0.1:8790", "http://[::1]:8790"):
        with TestClient(app, base_url=base, client=("::1", 1)) as c:
            assert c.get("/api/status").status_code == 200


def test_dns_rebinding_is_blocked(make_app):
    app = make_app()
    with TestClient(app, base_url="http://evil.example:8790", client=("127.0.0.1", 1)) as c:
        r = c.get("/api/status")
        assert r.status_code == 401
        assert r.json()["detail"].startswith("Anmeldung erforderlich")
        assert c.get("/api/session").json() == {"local": False, "authenticated": False}


def test_host_parsing():
    assert host_name("localhost:8790") == "localhost"
    assert host_name("[::1]:8790") == "[::1]"
    assert host_name("LOCALHOST") == "localhost"
    assert is_local_request("127.0.0.1", "localhost:5173")
    assert not is_local_request("127.0.0.1", "localhost.evil.com")
    assert not is_local_request("192.168.1.2", "localhost")
    assert normalize_code(" abcd-efgh ") == "ABCDEFGH"


def test_lan_requires_login_and_cookie(make_app):
    app = make_app()
    with lan_client(app) as c:
        assert c.get("/api/status").status_code == 401
        assert c.get("/api/chats").status_code == 401
        assert c.get("/media/x.png").status_code == 401
        assert c.get("/api/session").json() == {"local": False, "authenticated": False}
        r = c.post("/api/login", json={"code": "FALSCH99"})
        assert r.status_code == 401 and r.json() == {"detail": "Zugangscode falsch."}
        code = code_of(app)
        r = c.post("/api/login", json={"code": f"{code[:4].lower()}-{code[4:]}"})
        assert r.status_code == 200
        cookie = r.headers["set-cookie"]
        assert "studio_session=" in cookie
        assert "HttpOnly" in cookie
        assert "SameSite=strict" in cookie or "SameSite=Strict" in cookie
        assert "Max-Age=2592000" in cookie
        assert c.get("/api/status").status_code == 200
        assert c.get("/api/session").json() == {"local": False, "authenticated": True}


def test_forged_or_expired_cookie_rejected(make_app):
    clock = AuthClock()
    app = make_app(auth_clock=clock)
    with lan_client(app) as c:
        c.cookies.set("studio_session", "9999999999.abcd.deadbeef")
        assert c.get("/api/status").status_code == 401
        c.cookies.clear()
        c.post("/api/login", json={"code": code_of(app)})
        assert c.get("/api/status").status_code == 200
        clock.t += 31 * 24 * 3600
        assert c.get("/api/status").status_code == 401


def test_login_throttle_locks_ip_for_60_seconds(make_app):
    clock = AuthClock()
    app = make_app(auth_clock=clock)
    with lan_client(app) as c:
        for i in range(4):
            assert c.post("/api/login", json={"code": "XXXXXXXX"}).status_code == 401
        r = c.post("/api/login", json={"code": "XXXXXXXX"})
        assert r.status_code == 429
        assert r.headers["retry-after"] == "60"
        # auch der richtige Code wird während der Sperre abgelehnt
        r = c.post("/api/login", json={"code": code_of(app)})
        assert r.status_code == 429 and "Zu viele Fehlversuche" in r.json()["detail"]
        clock.t += 61
        assert c.post("/api/login", json={"code": code_of(app)}).status_code == 200
    # Sperre gilt pro IP
    clock2 = AuthClock()
    app2 = make_app(auth_clock=clock2)
    with lan_client(app2) as c1:
        for _ in range(5):
            c1.post("/api/login", json={"code": "XXXXXXXX"})
        with TestClient(app2, base_url="http://192.168.1.20:8790", client=("192.168.1.51", 1)) as c2:
            assert c2.post("/api/login", json={"code": code_of(app2)}).status_code == 200


def test_origin_check_on_state_changes(client):
    r = client.post("/api/chats", json={}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    r = client.post("/api/chats", json={}, headers={"Origin": "null"})
    assert r.status_code == 403
    r = client.post("/api/chats", json={}, headers={"Origin": "http://localhost:8790"})
    assert r.status_code == 201
    # ohne Origin (z. B. curl) erlaubt
    assert client.post("/api/chats", json={}).status_code == 201
    # GET wird nicht geprüft
    assert client.get("/api/chats", headers={"Origin": "http://evil.example"}).status_code == 200


def test_logout_clears_cookie(make_app):
    app = make_app()
    with lan_client(app) as c:
        c.post("/api/login", json={"code": code_of(app)})
        assert c.get("/api/status").status_code == 200
        c.post("/api/logout")
        assert c.get("/api/status").status_code == 401
