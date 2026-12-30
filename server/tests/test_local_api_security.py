"""The local API (/v1) is for programs on this computer only: Host, Origin, Sec-Fetch, OPTIONS, CORS."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def api(make_app, settings):
    settings.model_dir.mkdir(parents=True, exist_ok=True)
    app = make_app()
    with TestClient(app, base_url="http://127.0.0.1:8790", client=("127.0.0.1", 50000)) as c:
        c.patch("/api/local-api", json={"enabled": True})
        token = c.get("/api/local-api/token").json()["token"]
        yield app, c, {"Authorization": f"Bearer {token}"}


BODY = {"messages": [{"role": "user", "content": "Hi"}]}


@pytest.mark.parametrize("headers", [
    {"Origin": "http://127.0.0.1:8790"},          # even our own interface
    {"Origin": "https://evil.example"},
    {"Origin": "null"},
    {"Sec-Fetch-Site": "same-origin"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Sec-Fetch-Site": "same-site"},
    {"Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "empty"},
    {"Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"},
    {"Sec-Fetch-Mode": "cors", "Origin": "http://localhost:3000"},
    {"Sec-Fetch-Mode": "no-cors"},
    {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate"},  # typed into the address bar
])
def test_browsers_are_refused_even_with_the_token(api, headers):
    _app, c, auth = api
    for method, path, body in (("GET", "/v1/models", None), ("POST", "/v1/chat/completions", BODY)):
        r = c.request(method, path, headers={**auth, **headers}, json=body)
        assert r.status_code == 403, (path, headers)
        err = r.json()["error"]
        assert err["code"] == "browser_request" and err["type"] == "permission_error"
        assert not any(k.lower().startswith("access-control-") for k in r.headers)


def test_programs_pass(api):
    _app, c, auth = api
    assert c.get("/v1/models", headers=auth).status_code == 200
    # Sec-Fetch-Site "none" alone (no browser mode) is not a browser request
    assert c.get("/v1/models", headers={**auth, "Sec-Fetch-Site": "none"}).status_code == 200
    # the `fetch` of Node.js sends this one header alone, a browser always the others with it
    assert c.get("/v1/models", headers={**auth, "Sec-Fetch-Mode": "cors"}).status_code == 200
    assert c.get("/v1/models", headers={"Sec-Fetch-Mode": "cors"}).status_code == 401
    r = c.post("/v1/chat/completions", headers=auth, json=BODY)
    assert r.status_code == 200
    assert not any(k.lower().startswith("access-control-") for k in r.headers)
    # the usual security headers are there too
    assert r.headers["x-content-type-options"] == "nosniff"


def test_preflight_is_refused(api):
    _app, c, auth = api
    r = c.options("/v1/chat/completions", headers={"Access-Control-Request-Method": "POST"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "browser_request"
    assert "access-control-allow-origin" not in r.headers


@pytest.mark.parametrize("host", ["evil.example:8790", "127.0.0.1:9999", "localhost.evil.example:8790", "192.168.1.5:8790"])
def test_foreign_hosts_are_refused_in_openai_shape(api, host):
    app, _c, auth = api
    # no `with`: the app's lifespan already runs in the fixture's client
    r = TestClient(app, base_url=f"http://{host}", client=("127.0.0.1", 50001)).get("/v1/models", headers=auth)
    assert r.status_code == 421 and r.json()["error"]["code"] == "wrong_host"


@pytest.mark.parametrize("host", ["localhost:8790", "127.0.0.1:8790", "[::1]:8790"])
def test_loopback_hosts_work(api, host):
    app, _c, auth = api
    other = TestClient(app, base_url=f"http://{host}", client=("::1", 50001))
    assert other.get("/v1/models", headers=auth).status_code == 200


def test_non_loopback_clients_are_refused(api):
    app, _c, auth = api
    other = TestClient(app, base_url="http://127.0.0.1:8790", client=("192.168.1.20", 50001))
    r = other.get("/v1/models", headers=auth)
    assert r.status_code == 403 and r.json()["error"]["code"] == "local_only"


def test_chunked_body_over_the_limit(api):
    _app, c, auth = api

    def chunks():
        for _ in range(65):
            yield b"x" * 65536

    r = c.post("/v1/chat/completions", headers={**auth, "Content-Type": "application/json"}, content=chunks())
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_large"


def test_settings_routes_keep_the_normal_rules(api):
    _app, c, _auth = api
    # a foreign page cannot switch the API on or read the token
    assert c.patch("/api/local-api", json={"enabled": True}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.get("/api/local-api/token", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.post("/api/local-api/token", headers={"Origin": "null"}).status_code == 403
    # our own interface may
    r = c.get("/api/local-api/token", headers={"Sec-Fetch-Site": "same-origin", "Origin": "http://127.0.0.1:8790"})
    assert r.status_code == 200
