"""Unfinished layers of the image editor on the disk (layers.py)."""
import io
import json
import os
import time
import zipfile

import pytest
from PIL import Image

from studio_server import layers

PATH = layers.ENDPOINT
A, B, C = ("a"*32, "b"*32, "c"*32)


def png(color="red"):
    out = io.BytesIO()
    Image.new("RGB", (4, 3), color).save(out, "PNG")
    return out.getvalue()


def project(*pictures, **more):
    return {"version": 1, "width": 4, "height": 3, "border": 0, "index": 0, "clean": False,
            "layers": [{"png": p, "name": "Layer", "x": 1} for p in pictures], **more}


def put(client, name, picture, data=None):
    return client.put(f"{PATH}/{name}/{picture}", content=data or png(), headers={"content-type": "image/png"})


def test_layers_come_back_as_they_were(client, settings):
    assert client.get(PATH).json() == {"names": []}
    for picture, color in ((A, "red"), (B, "blue")):
        assert put(client, "workspace", picture, png(color)).status_code == 200
    assert client.get(PATH).json() == {"names": []}  # without its project a picture is nothing yet
    assert client.put(f"{PATH}/workspace", json=project(A, B, colorSpace="display-p3")).status_code == 200
    assert client.get(PATH).json() == {"names": ["workspace"]}
    assert client.get(f"{PATH}/workspace").json() == project(A, B, colorSpace="display-p3")
    assert client.get(f"{PATH}/workspace/{B}").content == png("blue")
    # A picture no layer uses any more goes, and only after the new version is written
    assert client.put(f"{PATH}/workspace", json=project(B, C)).status_code == 409
    assert client.get(f"{PATH}/workspace").json()["layers"][0]["png"] == A
    assert client.put(f"{PATH}/workspace", json=project(B)).status_code == 200
    folder = settings.data_path("layers") / "workspace"
    assert sorted(p.name for p in folder.iterdir()) == [f"{B}.png", "project.json"]
    assert client.delete(f"{PATH}/workspace").json() == {"removed": True}
    assert not folder.exists() and client.get(f"{PATH}/workspace").status_code == 404


@pytest.mark.parametrize("name", ["..", "%2e%2e", "a.b", "-x", "a%2Fb"])
def test_names_stay_inside_the_folder(client, settings, name):
    assert client.put(f"{PATH}/{name}/{A}", content=png()).status_code in (404, 405, 422)
    assert client.put(f"{PATH}/{name}", json=project(A)).status_code in (404, 405, 409, 422)
    assert not settings.data_path("layers").exists()


def test_only_png_and_only_known_pictures(client):
    assert put(client, "x", A, b"<svg/>").status_code == 422
    assert put(client, "x", "../../x").status_code in (404, 405, 422)
    assert client.put(f"{PATH}/x", json=project("../chats")).status_code == 422
    assert client.put(f"{PATH}/x", json=project(*[A]*13)).status_code == 422
    # 18 megapixels fit, other paths keep their small limit
    assert put(client, "x", A, png()+bytes(5_000_000)).status_code == 200


def test_layers_go_with_their_picture(client, settings, tmp_path):
    studio = client.app.state.studio
    kept, trashed, gone = (studio.images.save(png(), {}, f"B-{i}")["id"] for i in (1, 2, 3))
    for name in (kept, trashed, gone, "workspace"):
        put(client, name, A)
        client.put(f"{PATH}/{name}", json=project(A))
    studio.images.delete(trashed)
    for path in settings.images_dir.glob(f"{gone}*"):
        path.unlink()
    now = time.time_ns()+10**9  # the clock of Windows is too coarse to tell this from the lines above
    os.utime(settings.images_dir, ns=(now, now))
    assert studio.prune_unfinished() == 1
    assert client.get(PATH).json()["names"] == sorted([kept, trashed, "workspace"])


def test_pictures_without_a_project_go_after_a_day(client, settings):
    studio = client.app.state.studio
    studio.images.save(png(), {}, "B-1")
    for name in ("old", "new"):
        put(client, name, A)
    folder = settings.data_path("layers") / "old"
    os.utime(folder, (time.time() - 2 * 86400,) * 2)
    assert studio.prune_unfinished() == 1
    assert [p.name for p in settings.data_path("layers").iterdir()] == ["new"]


def test_a_new_picture_puts_the_one_before_aside(client, settings):
    path, root = layers.EARLIER, settings.data_path("layers")
    assert client.post(path).json() == {"kept": False} and client.get(path).json() == {"earlier": []}
    put(client, "workspace", A, png("red"))
    client.put(f"{PATH}/workspace", json=project(A, colorSpace="display-p3"))
    assert client.post(path).json() == {"kept": True}
    assert client.get(PATH).json() == {"names": []} and not (root / "workspace").exists()
    first, = client.get(path).json()["earlier"]
    assert (first["name"], first["layers"], first["width"], first["height"]) == ("Layer", 1, 4, 3)
    assert client.get(f"{path}/{first['id']}").content.startswith(b"\xff\xd8")
    # Going on with it puts the present one aside in turn
    put(client, "workspace", B, png("blue"))
    client.put(f"{PATH}/workspace", json=project(B))
    assert client.post(f"{path}/{first['id']}").json() == {"opened": True}
    assert client.get(f"{PATH}/workspace").json() == project(A, colorSpace="display-p3")
    assert client.get(f"{PATH}/workspace/{A}").content == png("red")
    second, = client.get(path).json()["earlier"]
    assert second["id"] != first["id"] and client.post(f"{path}/{first['id']}").status_code == 404
    # The daily cleaning keeps it, also that of an older version, which removes only folders
    client.app.state.studio.images.save(png(), {}, "B-1")
    client.app.state.studio.prune_unfinished()
    assert [entry["id"] for entry in client.get(path).json()["earlier"]] == [second["id"]]
    assert not any(entry.is_dir() for entry in root.iterdir() if entry.name != "workspace")
    assert client.delete(f"{path}/{second['id']}").json() == {"removed": True}
    assert client.get(path).json() == {"earlier": []}


def test_what_another_window_saved_is_put_aside_not_overwritten(client, settings):
    path = f"{PATH}/workspace"

    def save(base, *pictures):
        answer = client.put(path, params={"base": base}, json=project(*pictures))
        return answer.headers.get("etag"), answer.json()

    def aside():
        return [entry["layers"] for entry in client.get(layers.EARLIER).json()["earlier"]]

    put(client, "workspace", A)
    first, answer = save("", A)
    assert answer == {"saved": True, "aside": False} and client.get(path).headers["etag"] == first
    # One window begins a new picture and goes on with it …
    client.post(layers.EARLIER)
    put(client, "workspace", B, png("blue"))
    second = save("", B)[0]
    put(client, "workspace", C, png("green"))
    second, answer = save(second, B, C)
    assert not answer["aside"] and aside() == [1]
    # … and the other one, which has never seen it, moves its own layer
    assert client.put(path, params={"base": first}, json=project(A)).status_code == 409
    put(client, "workspace", A)
    third, answer = save(first, A)
    assert answer["aside"] and sorted(aside()) == [1, 2]
    folder = settings.data_path("layers") / "workspace"
    assert sorted(p.name for p in folder.iterdir()) == [f"{A}.png", "project.json"]
    # Only its own pictures are in it, not what the other window had just sent
    name = next(entry["id"] for entry in client.get(layers.EARLIER).json()["earlier"] if entry["layers"] == 2)
    with zipfile.ZipFile(settings.data_path("layers") / f"{name}.zip") as box:
        assert sorted(box.namelist()) == sorted([f"{B}.png", f"{C}.png", "preview.jpg", "project.json"])
    # A window whose layers are all gone removes only its own
    assert client.delete(path, params={"base": second}).json() == {"removed": False}
    assert client.get(path).headers["etag"] == third
    assert client.delete(path, params={"base": third}).json() == {"removed": True}
    # A page of an older version says nothing about it: as before
    put(client, "workspace", A)
    save("", A)
    assert client.put(path, json=project(A, index=0, border=5)).json() == {"saved": True, "aside": False}


def test_a_damaged_earlier_picture_leaves_the_present_one_alone(client, settings):
    path, root = layers.EARLIER, settings.data_path("layers")
    put(client, "workspace", A)
    client.put(f"{PATH}/workspace", json=project(A))
    client.post(path)
    name = client.get(path).json()["earlier"][0]["id"]
    with zipfile.ZipFile(root / f"{name}.zip", "w") as box:
        box.writestr("project.json", json.dumps(project(A)))
        box.writestr(f"../{A}.png", png())
    put(client, "workspace", B)
    client.put(f"{PATH}/workspace", json=project(B))
    assert client.post(f"{path}/{name}").status_code == 422
    assert client.get(f"{PATH}/workspace").json()["layers"][0]["png"] == B
    assert client.get(f"{path}/{name}").status_code == 404  # no picture of it either
    (root / f"{name}.zip").write_bytes(b"x")
    assert client.get(path).json() == {"earlier": []}
    for odd in ("..", "earlier-1", "workspace", "earlier-20261231-120000-abcd%2F.."):
        assert client.delete(f"{path}/{odd}").status_code in (404, 405, 422)
