"""Gallery and path traversal at /media."""

import json
import os

import pytest

from studio_server.images import ImageStore

from conftest import PNG


def add_image(settings, sheet="B-0001", seed=1):
    store = ImageStore(settings.bilder_dir, settings.bilder_trash_dir)
    return store.save(PNG, {"prompt": "p", "seed": seed, "preset": "entwurf", "width": 1216, "height": 896}, sheet)


@pytest.fixture
def secret_files(settings):
    settings.ensure_dirs()
    (settings.daten_dir / "geheim.txt").write_text("geheim")
    (settings.home / "geheim.png").write_bytes(PNG)
    return settings


def test_media_serves_image(client, settings):
    img = add_image(settings)
    r = client.get(img["url"])
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"


@pytest.mark.parametrize(
    "path",
    [
        "/media/../daten/zugangscode.txt",
        "/media/..%2Fdaten%2Fzugangscode.txt",
        "/media/%2e%2e%2fgeheim.png",
        "/media/..%2F..%2Fgeheim.png",
        "/media/%2Fetc%2Fpasswd",
        "/media/.hidden.png",
        "/media/x.json",
        "/media/..",
        "/media/a%00.png",
        "/media/link.png",
    ],
)
def test_media_path_traversal_blocked(client, secret_files, settings, path):
    os.symlink(settings.home / "geheim.png", settings.bilder_dir / "link.png")
    r = client.get(path)
    # The client normalizes "/media/../x" to "/x" (SPA route) - what matters: nothing secret
    assert r.status_code in (400, 404, 503), path
    assert b"geheim" not in r.content
    assert PNG not in r.content


def test_media_json_sidecar_not_served(client, settings):
    img = add_image(settings)
    assert client.get(f"/media/{img['id']}.json").status_code == 404


def test_gallery_list_cursor_and_delete(client, settings):
    ids = [add_image(settings, sheet=f"B-{i:04d}", seed=i)["id"] for i in range(1, 6)]
    r = client.get("/api/images", params={"limit": 2})
    body = r.json()
    assert body["total"] == 5
    assert [i["id"] for i in body["items"]] == sorted(ids, reverse=True)[:2]
    assert body["items"][0]["url"].startswith("/media/")
    seen = [i["id"] for i in body["items"]]
    while body["next_cursor"]:
        body = client.get("/api/images", params={"limit": 2, "cursor": body["next_cursor"]}).json()
        seen += [i["id"] for i in body["items"]]
    assert seen == sorted(ids, reverse=True)

    target = ids[0]
    assert client.get(f"/api/images/{target}").json()["seed"] == 1
    assert client.delete(f"/api/images/{target}").status_code == 204
    assert client.get(f"/api/images/{target}").status_code == 404
    assert client.delete(f"/api/images/{target}").status_code == 404
    trash = sorted(p.name for p in settings.bilder_trash_dir.iterdir())
    assert trash == [f"{target}.json", f"{target}.png"]
    assert client.get("/api/images").json()["total"] == 4
    assert client.get("/api/images/..%2F..%2Fdaten").status_code == 404


def test_metadata_sidecar_written(settings):
    img = add_image(settings, seed=99)
    meta = json.loads((settings.bilder_dir / f"{img['id']}.json").read_text())
    assert meta["seed"] == 99 and meta["file"] == f"{img['id']}.png"


def test_spa_fallback_and_static_traversal(client, settings):
    settings.static_dir.mkdir(parents=True)
    (settings.static_dir / "index.html").write_text("<html>SPA</html>")
    (settings.static_dir / "assets").mkdir()
    (settings.static_dir / "assets" / "app.js").write_text("js")
    settings.ensure_dirs()
    (settings.home / "geheim.txt").write_text("geheim")
    assert client.get("/").text == "<html>SPA</html>"
    assert client.get("/galerie/123").text == "<html>SPA</html>"
    r = client.get("/assets/app.js")
    assert r.text == "js" and "immutable" in r.headers["cache-control"]
    for path in ("/%2e%2e/geheim.txt", "/..%2Fgeheim.txt", "/assets/..%2F..%2Fgeheim.txt"):
        r = client.get(path)
        assert "geheim" not in r.text, path
    r = client.get("/api/gibtsnicht")
    assert r.status_code == 404 and r.json() == {"detail": "Nicht gefunden."}
