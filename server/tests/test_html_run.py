"""The page for HTML with scripts: a policy of its own that lets nothing out and nothing near Studio."""

from studio_server import html_run
from studio_server.security import CONTENT_SECURITY_POLICY


def policy(text: str) -> dict[str, str]:
    return dict((part.strip().split(" ", 1) + [""])[:2] for part in text.split(";"))


def test_the_page_is_sealed(client):
    answer = client.get(html_run.PATH)
    assert answer.status_code == 200 and answer.headers["content-type"].startswith("text/html")
    rules = policy(answer.headers["content-security-policy"])
    assert rules["default-src"] == "'none'" and rules["form-action"] == "'none'" and rules["base-uri"] == "'none'"
    assert rules["script-src"] == rules["style-src"] == "'unsafe-inline'"
    for kind in ("img-src", "font-src", "media-src"):
        assert rules[kind] == "data: blob:"
    # connections, frames, workers and plugins fall back to 'none'
    assert not {"connect-src", "frame-src", "child-src", "worker-src", "object-src"} & set(rules)
    assert "http" not in answer.headers["content-security-policy"] and "'self'" not in rules["script-src"]
    # only Studio itself may show it, and even opened alone it has no origin
    assert rules["frame-ancestors"] == "'self'" and answer.headers["x-frame-options"] == "SAMEORIGIN"
    assert set(rules["sandbox"].split()) == {"allow-scripts", "allow-forms"}
    assert answer.headers["x-dns-prefetch-control"] == "off" and answer.headers["cache-control"] == "no-store"
    assert "camera=()" in answer.headers["permissions-policy"]
    # no connection to anywhere else, also of the kinds the policy does not know (WebRTC, preconnect)
    assert answer.headers["connection-allowlist"] == "(response-origin)"
    # only the window around it can fill it
    assert "event.source !== parent" in answer.text and "http" not in answer.text


def test_studio_itself_keeps_its_policy(client):
    """The page above is the only one with inline scripts, and the frames of Studio stay on this computer."""
    rules = policy(CONTENT_SECURITY_POLICY)
    assert rules["script-src"] == "'self'" and rules["default-src"] == "'self'" and rules["frame-ancestors"] == "'none'"
    assert "frame-src" not in rules and "child-src" not in rules
    answer = client.get("/api/status")
    assert answer.headers["content-security-policy"] == CONTENT_SECURITY_POLICY and answer.headers["x-frame-options"] == "DENY"


def test_the_running_page_reaches_nothing(client):
    """A frame without an origin comes as a foreign page: "null" as the origin, or as a cross-site navigation."""
    for headers in ({"Origin": "null", "Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe"}):
        assert client.get("/api/chats", headers=headers).status_code == 403
        assert client.get("/", headers=headers).status_code == 403
    assert client.post("/api/agent/runs", json={}, headers={"Origin": "null"}).status_code == 403
