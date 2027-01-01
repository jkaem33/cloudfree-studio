"""The video area: orders that wait for their turn, clips in parts, films from pictures, the list and its trash."""
import asyncio
import base64
import contextlib
import errno
import io
import json
import os
import shutil
import threading
import time
import wave
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import av
import numpy as np
import pytest
from fastapi import Response
from PIL import Image

from conftest import wait_for
from studio_server import backup, creative, enterprise, film, i18n, picture_film, platform_support, temporal, videos

pytestmark = pytest.mark.usefixtures("on_mac")


def clip(path, frames, shade=0, size=(832, 512), fps=24):
    with av.open(str(path), mode="w", format="mp4") as target:
        track = target.add_stream("libx264", rate=fps)
        track.cctx.width, track.cctx.height = size
        track.cctx.pix_fmt = "yuv420p"
        for i in range(frames):
            frame = av.VideoFrame.from_image(Image.new("RGB", size, (shade + i, 80, 120)))
            frame.pts = i
            target.mux(track.encode(frame))
        target.mux(track.encode())


@pytest.fixture
def area(client, monkeypatch, tmp_path):
    """The client with an installed video model whose clips are made here, one shade per part."""
    studio = client.app.state.studio
    manager = studio.models
    monkeypatch.setattr(creative.platform_support, "IS_MACOS", True)
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.role == "video")
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: e.role == "video")
    monkeypatch.setattr(videos, "RETRY", (.05, .05, .05))
    asked = []

    async def render(body, cancel, report):
        asked.append(body)
        for step in range(3):
            report(step, 3)
            await asyncio.sleep(.01)
            if cancel.is_set():
                raise creative.HTTPException(499)
        path = tmp_path / f"made-{len(asked)}.mp4"
        clip(path, body.frames, 40 * len(asked))
        return Response(path.read_bytes(), media_type="video/mp4", headers={"X-Render-Seconds": "2"})

    monkeypatch.setattr(studio, "render_media", render)
    client.asked = asked
    return client


def listed(client):
    return client.get(videos.ENDPOINT).json()


def one(client, video_id, *states):
    found = {}

    def there():
        found.update(next((v for v in listed(client)["videos"] if v["id"] == video_id), {}))
        return found.get("state") in states
    assert wait_for(there, 20), found
    return found


def picture(color=(200, 30, 30), size=(900, 600)):
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, "PNG")
    return data.getvalue()


def upload(client, data, what="picture"):
    answer = client.post(f"{videos.ENDPOINT}/{what}", content=data)
    assert answer.status_code == 201, answer.text
    return answer.json()[what]


def order(client, **more):
    answer = client.post(videos.ENDPOINT, json={"prompt": "A lake at dawn, slow push in.", **more})
    assert answer.status_code == 201, answer.text
    return answer.json()


def test_without_a_model_the_area_still_answers(client):
    assert listed(client) == {"videos": [], "models": [], "guide": {}, "blocked": None, "trash": 0}
    answer = client.post(videos.ENDPOINT, json={"prompt": "A lake"})
    assert answer.status_code == 409 and "Videomodell" in answer.json()["detail"]


def test_the_name_comes_from_the_own_words(area):
    own = "Eine Katze springt über die Mauer, langsam und von der Seite gefilmt · Teil 2"
    named = order(area, title=f"  {own} ")
    assert named["title"] == own and named["prompt"] == "A lake at dawn, slow push in."
    assert order(area, title=" ")["title"] == "A lake at dawn, slow push in"


def test_a_joined_film_says_so_once():
    assert videos.joined_name("Waves · Teil 2") == "Waves · Teil 2 · am Stück"
    assert videos.joined_name("Waves · am Stück") == "Waves · am Stück" and videos.joined_name("Waves · in one piece") == "Waves · in one piece"
    assert videos.joined_name("Wellen am Strand " * 7) == "Wellen am Strand Wellen am Strand … · am Stück"
    assert videos.joined_name("Wellen am Strand " * 7 + "· Teil 2") == "Wellen am Strand Wellen am … · Teil 2 · am Stück"


def test_a_long_clip_goes_on_from_its_last_frame(area):
    models = listed(area)["models"]
    assert [m["text_only"] for m in models] == [False, True]
    assert models[0]["lengths"] == [1, 2, 4, 6, 10]
    ordered = order(area, length=4, size="832x512", seed=7)
    assert ordered["state"] == "waiting" and ordered["title"] == "A lake at dawn, slow push in"
    done = one(area, ordered["id"], "done", "failed")
    assert done["state"] == "done", done
    # two parts of 49 frames; the frame both have is there once
    assert done["duration"] == round(97 / 24, 2) and (done["width"], done["height"]) == (832, 512)
    first, second = area.asked
    assert (first.seed, second.seed, first.frames) == (7, 8, 49)
    assert first.image is None and second.image
    red = np.asarray(Image.open(io.BytesIO(__import__("base64").b64decode(second.image))).convert("RGB"))[..., 0].mean()
    assert abs(red - 88) < 8  # the last frame of the first part (40 + 48)
    file = area.get(done["url"])
    assert file.headers["content-type"] == "video/mp4" and file.content[4:8] == b"ftyp"
    part = area.get(done["url"], headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100  # a player asks for pieces
    assert "attachment" in area.get(done["url"] + "?download=1").headers["content-disposition"]
    assert Image.open(io.BytesIO(area.get(done["poster"]).content)).size == (640, 394)
    # what its parts took says how long the next one of twice the length takes: the later ones begin half finished
    studio = area.app.state.studio.videos
    row = studio.rows[done["id"]]
    assert len(row["times"]) == 2 and done["seconds"] == round(sum(row["times"]), 1)
    assert not list(studio.root.glob("*.part"))
    row["times"] = [100, 40]
    assert studio.expected({**row, "state": "waiting", "parts": 4}) == 220


def test_the_parts_of_a_clip_say_how_long_the_next_one_takes(area):
    """Only the first part of a clip from a text is made from words alone; the rest goes on from a picture."""
    studio = area.app.state.studio.videos
    clip_of = {"kind": "clip", "state": "done", "model": "m", "size": "832x512", "frames": 49, "strength": .65, "finished_at": "2026-12-30T10:00:00Z"}
    studio.rows["long"] = {**clip_of, "id": "long", "parts": 5, "seconds": 1346, "times": [498, 212, 212, 212, 212]}
    waiting = {**clip_of, "state": "waiting", "parts": 1}
    assert studio.expected(waiting) == 498
    assert studio.expected({**waiting, "start": True}) == 212
    assert studio.expected({**waiting, "parts": 3}) == 498 + 2 * 212
    assert studio.expected({**waiting, "size": "640x384"}) == round(498 * 640 * 384 / (832 * 512))
    # the share of each part in the progress follows from it
    assert [round(w, 3) for w in studio._weights({**waiting, "parts": 3})] == [1, round(212 / 498, 3), round(212 / 498, 3)]
    # the parts that are finished say the most
    assert [round(w, 3) for w in studio._weights({**waiting, "parts": 4, "times": [400., 180., 220.]})] == [1, .5, .5, .5]
    # one that got only its first part, and an old one of which only the sum is known, mislead nobody
    studio.rows["long"].update(times=[500], note="Only 1 of 5 parts")
    assert studio.expected(waiting) == 500 and studio.expected({**waiting, "parts": 3}) == 500 + 2 * 325
    del studio.rows["long"]["times"]
    assert studio.expected(waiting) is None
    # the page gets the same numbers for each length and format
    studio.rows["long"].update(times=[498, 212], note=None)
    pace = studio.paces({"id": "m", "template": True, "text_only": False})
    assert round(pace["words"][10] * 832 * 512) == 1346 and round(pace["picture"][2] * 832 * 512) == 212
    # an engine without a template takes the same time for each part, and what was measured counts more than its guess
    plain = {**clip_of, "strength": None, "model": "pc"}
    studio.rows["pc"] = {**plain, "id": "pc", "parts": 5, "times": [60] * 5}
    assert studio.expected({**plain, "state": "running", "parts": 5, "expected": 4325}) == 300
    assert studio.expected({**plain, "model": "new", "state": "running", "parts": 5, "expected": 4325}) == 4325


def test_clips_from_a_picture_do_not_say_how_long_one_from_a_text_takes(area):
    studio = area.app.state.studio.videos
    for name, seconds, more in (("text", 498, {}), ("a", 200, {"start": True}), ("b", 212, {"start": True}), ("c", 220, {"start": True})):
        studio.rows[name] = {"id": name, "kind": "clip", "state": "done", "model": "m", "size": "832x512", "parts": 1, "frames": 49,
                             "strength": .65, "seconds": seconds, "finished_at": f"2026-12-30T10:00:0{len(studio.rows)}Z", **more}
    waiting = {**studio.rows["text"], "state": "waiting"}
    assert studio.expected(waiting) == 498
    assert studio.expected({**waiting, "start": True}) == 212
    del studio.rows["text"]
    assert studio.expected(waiting) is None  # no promise instead of a wrong one


def test_a_clip_can_begin_with_a_picture_and_with_a_video(area):
    first = order(area, length=1, picture=upload(area, picture()))
    assert one(area, first["id"], "done")["start"] is True
    assert area.asked[0].image and area.asked[0].frames == 33
    more = order(area, length=1, from_video=first["id"])
    one(area, more["id"], "done")
    assert area.asked[1].image != area.asked[0].image
    text_only = listed(area)["models"][1]["id"]
    refused = area.post(videos.ENDPOINT, json={"prompt": "x", "length": 1, "model": text_only, "from_video": first["id"]})
    assert refused.status_code == 422
    assert area.post(videos.ENDPOINT, json={"prompt": "x", "length": 10, "model": text_only}).status_code == 422
    assert area.post(videos.ENDPOINT, json={"prompt": "x", "image_id": "nope"}).status_code == 404
    assert area.post(videos.ENDPOINT + "/picture", content=b"no picture").status_code == 422
    assert not list(area.app.state.studio.videos.root.glob("*.upload"))[1:]


def test_an_order_waits_with_its_reason_and_then_starts(area, monkeypatch):
    studio = area.app.state.studio
    render, gates = studio.render_media, ["Zu wenig Akku"]

    async def gated(body, cancel, report):
        if gates:
            raise creative.Later(gates[0])
        return await render(body, cancel, report)
    monkeypatch.setattr(studio, "render_media", gated)
    first = order(area, length=1)
    assert wait_for(lambda: listed(area)["videos"][0]["hold"] == "Zu wenig Akku", 5)
    assert listed(area)["videos"][0]["state"] == "waiting"
    gates.clear()
    assert one(area, first["id"], "done")["hold"] is None
    # an answer in front of it
    studio.workbench.holder = creative.Holder("text", "Qwen")
    second = order(area, length=1)
    assert wait_for(lambda: "laufende" in (listed(area)["videos"][0]["hold"] or ""), 5)
    stopped = area.post(f"{videos.ENDPOINT}/{second['id']}/stop").json()
    assert stopped["state"] == "stopped" and stopped["hold"] is None
    studio.workbench.holder = None


def test_stop_and_again(area, monkeypatch):
    studio = area.app.state.studio
    render, hold = studio.render_media, [True]

    async def slow(body, cancel, report):
        report(1, 4)
        while hold and not cancel.is_set():
            await asyncio.sleep(.01)
        return await render(body, cancel, report)
    monkeypatch.setattr(studio, "render_media", slow)
    ordered = order(area, length=2, seed=5)
    assert wait_for(lambda: listed(area)["videos"][0]["percent"] == 12, 5)  # one of four steps, and after them the pictures are made
    assert area.delete(f"{videos.ENDPOINT}/{ordered['id']}").status_code == 409
    area.post(f"{videos.ENDPOINT}/{ordered['id']}/stop")
    one(area, ordered["id"], "stopped")
    hold.clear()
    again = area.post(f"{videos.ENDPOINT}/{ordered['id']}/again").json()
    assert one(area, again["id"], "done")["seed"] == 5  # nothing came of it: the same once more
    assert [v["id"] for v in listed(area)["videos"]] == [again["id"]]
    other = area.post(f"{videos.ENDPOINT}/{again['id']}/again").json()
    assert one(area, other["id"], "done")["seed"] != 5
    assert len(listed(area)["videos"]) == 2


def test_finished_parts_survive_a_failure(area, monkeypatch):
    studio = area.app.state.studio
    render = studio.render_media

    async def breaks(body, cancel, report):
        if len(area.asked) == 2:
            raise creative.HTTPException(409, "Zu wenig Speicher")
        return await render(body, cancel, report)
    monkeypatch.setattr(studio, "render_media", breaks)
    done = one(area, order(area, length=6)["id"], "done", "failed")
    assert done["state"] == "done" and "2 von 3" in done["note"] and "Zu wenig Speicher" in done["note"]
    assert done["duration"] == round(97 / 24, 2)
    # the parts stay with it, and only the missing one is made if the person wants it
    assert done["unfinished"] and len(list(studio.videos.root.glob("*.part"))) == 2
    seeds = [body.seed for body in area.asked]
    monkeypatch.setattr(studio, "render_media", render)
    whole = area.post(f"{videos.ENDPOINT}/{done['id']}/again?finish=true").json()
    whole = one(area, whole["id"], "done", "failed")
    assert whole["duration"] == round((3 * 49 - 2) / 24, 2) and not whole["note"] and not whole["unfinished"]
    assert [body.seed for body in area.asked] == [*seeds, seeds[0] + 2] and not list(studio.videos.root.glob("*.part"))
    assert area.post(f"{videos.ENDPOINT}/{done['id']}/again?finish=true").status_code == 409  # not all of it once more
    assert {v["id"]: v["unfinished"] for v in listed(area)["videos"]} == {done["id"]: False, whole["id"]: False}  # both films stay
    area.asked.clear()
    monkeypatch.setattr(studio, "render_media", lambda *a: (_ for _ in ()).throw(creative.HTTPException(409, "Kaputt")))
    assert one(area, order(area, length=1)["id"], "failed")["error"] == "Kaputt"


def test_a_stopped_clip_goes_on_after_its_last_finished_part(area, monkeypatch):
    studio = area.app.state.studio
    render, wait = studio.render_media, [True]

    async def slow(body, cancel, report):
        while wait and body.seed == 7 and not cancel.is_set():
            report(1, 4)
            await asyncio.sleep(.01)
        if cancel.is_set():
            raise creative.HTTPException(499)
        return await render(body, cancel, report)
    monkeypatch.setattr(studio, "render_media", slow)
    ordered = order(area, length=6, seed=5)
    row = studio.videos.rows[ordered["id"]]
    assert wait_for(lambda: len(row.get("times") or ()) == 2 and (row.get("percent") or 0) > 60, 20), row
    assert studio.videos.job()["total"] == 100
    area.post(f"{videos.ENDPOINT}/{ordered['id']}/stop")
    stopped = one(area, ordered["id"], "stopped")
    assert "2 von 3 Teilen" in stopped["error"] and "Noch einmal versuchen" in stopped["error"]
    assert studio.videos.job() is None
    wait.clear()
    again = area.post(f"{videos.ENDPOINT}/{ordered['id']}/again").json()
    done = one(area, again["id"], "done")
    assert [body.seed for body in area.asked] == [5, 6, 7] and area.asked[-1].image
    assert done["duration"] == round((3 * 49 - 2) / 24, 2) and done["seconds"] >= sum(row["times"])
    assert not list(studio.videos.root.glob("*.part")) and [v["id"] for v in listed(area)["videos"]] == [again["id"]]


def left_behind(area, **more):
    """A clip with two of its three parts, as it lies on the disk."""
    studio, ident = area.app.state.studio.videos, "b" * 16
    studio.root.mkdir(parents=True, exist_ok=True)
    for part in (0, 1):
        clip(studio.root / f"{ident}.{part}.part", 49, 40 * part)
    (studio.root / f"{ident}.json").write_text(json.dumps({
        "kind": "clip", "state": "failed", "title": "Lake", "prompt": "A lake", "created_at": videos.now_iso(), "tried": 1, "error": "Kaputt",
        "model": listed(area)["models"][0]["id"], "size": "832x512", "length": 6, "parts": 3, "frames": 49, "strength": .65, "seed": 100,
        "times": [300, 200], **more}), encoding="utf-8")
    studio.load()
    return ident


def test_a_clip_that_an_earlier_version_finished_is_whole(area):
    """4.0.1 makes a clip that waited between two parts from the start, and leaves the parts beside it."""
    root = area.app.state.studio.videos.root
    root.mkdir(parents=True, exist_ok=True)
    clip(root / f"{'b' * 16}.mp4", 145)
    made = {"state": "done", "error": None, "suffix": ".mp4", "finished_at": videos.now_iso()}
    ident = left_behind(area, **made, note=None)
    assert not list(root.glob("*.part"))
    for part in (0, 1):
        shutil.copy(root / f"{ident}.mp4", root / f"{ident}.{part}.part")
    assert listed(area)["videos"][0]["state"] == "done" and not listed(area)["videos"][0]["unfinished"]
    assert area.post(f"{videos.ENDPOINT}/{ident}/again?finish=true").status_code == 409
    left_behind(area, **made, note="Nur 2 von 3 Teilen sind fertig: Kaputt")  # one that ended early keeps them
    assert listed(area)["videos"][0]["unfinished"] and len(list(root.glob("*.part"))) == 2
    # and still does when the end of its file is damaged, where that stands
    note = root / f"{ident}.json"
    text = json.dumps(json.loads(note.read_text("utf-8")), indent=2)
    note.write_text(text[:text.index('"note"') + 20], "utf-8")
    area.app.state.studio.videos.load()
    assert listed(area)["videos"][0]["unfinished"] and len(list(root.glob("*.part"))) == 2


def test_two_clicks_make_a_clip_go_on_once(area):
    ident, studio = left_behind(area), area.app.state.studio.videos

    async def twice():
        return await asyncio.gather(studio.again(ident), studio.again(ident), return_exceptions=True)
    refused, taken = sorted(area.portal.call(twice), key=lambda answer: isinstance(answer, dict))
    assert one(area, taken["id"], "done", "failed")["state"] == "done" and refused.status_code == 409
    assert [body.seed for body in area.asked] == [102] and len(listed(area)["videos"]) == 1


def test_what_goes_on_is_said_only_while_its_parts_are_there(area):
    left_behind(area)
    root = area.app.state.studio.videos.root
    assert listed(area)["videos"][0]["error"].startswith("Kaputt 2 von 3 Teilen")
    for part in root.glob("*.part"):  # a backup leaves them out
        part.unlink()
    assert listed(area)["videos"][0]["error"] == "Kaputt"


def test_trying_again_on_a_full_disk_leaves_nothing_behind(area, monkeypatch):
    ident = left_behind(area, start=True)
    root = area.app.state.studio.videos.root
    (root / f"{ident}.start.png").write_bytes(picture())
    before = sorted(p.name for p in root.iterdir())

    def full(source, target):
        Path(target).write_bytes(b"half")
        raise OSError(errno.ENOSPC, "full")
    with monkeypatch.context() as patch:
        patch.setattr(videos.shutil, "copyfile", full)
        assert area.post(f"{videos.ENDPOINT}/{ident}/again").status_code == 507
    assert sorted(p.name for p in root.iterdir()) == before
    again = area.post(f"{videos.ENDPOINT}/{ident}/again").json()
    assert one(area, again["id"], "done", "failed")["state"] == "done" and [body.seed for body in area.asked] == [102]


def test_an_older_order_with_a_large_start_picture_works_now(area):
    ident = left_behind(area, start=True, times=None)
    Image.effect_noise((3840, 2160), 90).convert("RGB").save(area.app.state.studio.videos.root / f"{ident}.start.png")
    again = area.post(f"{videos.ENDPOINT}/{ident}/again").json()
    assert one(area, again["id"], "done", "failed")["state"] == "done"
    assert max(Image.open(io.BytesIO(base64.b64decode(area.asked[0].image))).size) == 1600


def test_a_film_from_pictures_can_be_stopped(area, monkeypatch):
    begun = threading.Event()

    def make(pictures, output, *, cancelled, **more):
        begun.set()
        while not cancelled():
            time.sleep(.01)
        raise picture_film.Cancelled
    monkeypatch.setattr(picture_film, "make", make)
    answer = area.post(videos.ENDPOINT + "/film", json={"images": ["upload:" + upload(area, picture())], "seconds": 2}).json()
    assert begun.wait(10)
    area.post(f"{videos.ENDPOINT}/{answer['id']}/stop")
    assert one(area, answer["id"], "stopped")["error"] is None
    assert area.delete(f"{videos.ENDPOINT}/{answer['id']}").status_code == 200


@pytest.mark.parametrize("more", [{"state": "waiting", "created_at": "2026-01-01T10:00:00Z"}, {"state": "running", "tried": 2}])
@pytest.mark.parametrize("kind", ["film", "clip"])
def test_studio_starts_with_any_order_that_was_left(client, kind, more):
    """The least an older note can have: a film never had parts."""
    studio = client.app.state.studio
    studio.videos.root.mkdir(parents=True, exist_ok=True)
    (studio.videos.root / f"{'a' * 16}.json").write_text(json.dumps({
        "kind": kind, "title": "x", "size": "1920x1080", "each": 2, "images": ["g"], "duration": 2, "created_at": videos.now_iso(), **more}))
    again = videos.Videos(studio)
    assert again.view(again.rows["a" * 16])["state"] == "stopped"


def test_the_percent_never_goes_back_and_says_since_when(area):
    studio = area.app.state.studio.videos
    row = {"id": "x", "kind": "clip", "state": "running", "size": "832x512", "parts": 3, "started_at": "2026-12-30T10:00:00.000Z"}
    studio.progress(row, .504)
    first = studio.view(row)
    assert first["percent"] == 50 and first["percent_at"]
    row["percent_at"] = "2026-12-30T10:05:00.000Z"
    studio.progress(row, .46)  # the next part takes longer than the last clips said
    assert row["percent"] == 50 and row["percent_at"] == "2026-12-30T10:05:00.000Z"
    studio._shift(row, 60)  # it waited for somebody else: both move
    assert (row["started_at"], row["percent_at"]) == ("2026-12-30T10:01:00.000Z", "2026-12-30T10:06:00.000Z")
    studio.progress(row, .51)
    assert row["percent"] == 51 and row["percent_at"] > "2026-12-31"
    row["percent"] = None  # stopped: it begins anew
    assert studio.view(row)["percent_at"] is None
    studio.progress(row, .01)
    assert row["percent"] == 1


def test_a_restart_keeps_the_finished_parts(area):
    """Of the files that are there only those count that are written down with their time, and that can be read."""
    studio = area.app.state.studio.videos
    ident = "0123456789abcdef"
    studio.root.mkdir(parents=True, exist_ok=True)
    for part in (0, 1, 3):
        clip(studio.root / f"{ident}.{part}.part", 49, 40 * part)
    (studio.root / f"{ident}.2.part").write_bytes(b"half a file")
    (studio.root / f"{ident}.json").write_text(json.dumps({
        "kind": "clip", "state": "running", "title": "Lake", "prompt": "A lake", "created_at": videos.now_iso(), "started_at": videos.now_iso(), "tried": 1,
        "model": listed(area)["models"][0]["id"], "size": "832x512", "length": 10, "parts": 5, "frames": 49, "strength": .65, "seed": 100,
        "times": [300, 200, 100]}), encoding="utf-8")
    studio.load()
    started = []
    weigh = studio._weights
    studio._weights = lambda row: started.append(dict(row)) or weigh(row)
    studio.wake["clip"].set()
    done = one(area, ident, "done", "failed")
    assert done["state"] == "done" and [body.seed for body in area.asked] == [102, 103, 104]
    assert done["seconds"] > 500 and done["duration"] == round((5 * 49 - 4) / 24, 2)
    # the page reckons the time left from the start: the work of before is in it
    began = videos.datetime.fromisoformat(started[0]["started_at"])
    assert 499 < (videos.datetime.now().astimezone() - began).total_seconds() < 560


def test_a_clip_that_waits_between_two_parts_says_why_and_its_waiting_is_no_work(area, monkeypatch):
    studio = area.app.state.studio
    render, held = studio.render_media, [True]

    async def gated(body, cancel, report):
        if held and body.image:
            raise creative.Later("Zu wenig Akku")
        return await render(body, cancel, report)
    monkeypatch.setattr(studio, "render_media", gated)
    ordered = order(area, length=4)
    assert wait_for(lambda: listed(area)["videos"][0]["hold"] == "Zu wenig Akku", 10)
    waiting = listed(area)["videos"][0]
    assert waiting["state"] == "running" and waiting["percent"] and studio.videos.job() is None
    time.sleep(1.2)
    held.clear()
    done = one(area, ordered["id"], "done")
    row = studio.videos.rows[ordered["id"]]
    whole = (videos.datetime.fromisoformat(row["finished_at"]) - videos.datetime.fromisoformat(waiting["started_at"])).total_seconds()
    assert done["hold"] is None and done["seconds"] < whole - 1


@pytest.mark.parametrize("problem", [OSError(28, "full"), ValueError("no picture")])
def test_finished_parts_survive_any_failure_of_a_later_one(area, monkeypatch, problem):
    last, calls = videos.picture_film.last_frame, []

    def broken(path, engine=False):
        calls.append(path)
        if len(calls) == 2:
            raise problem
        return last(path, engine)
    monkeypatch.setattr(videos.picture_film, "last_frame", broken)
    done = one(area, order(area, length=6)["id"], "done", "failed")
    assert done["state"] == "done" and "1 von 3 Teilen" in done["note"], done


def test_going_on_from_a_large_film_sends_a_picture_the_engine_takes(area):
    big = area.app.state.studio.videos.root.parent / "big.png"
    Image.effect_noise((3840, 2160), 90).convert("RGB").save(big)
    ordered = order(area, length=1, picture=upload(area, big.read_bytes()))
    assert one(area, ordered["id"], "done", "failed")["state"] == "done"
    assert max(Image.open(io.BytesIO(area.get(listed(area)["videos"][0]["start_url"]).content)).size) == 1600


def test_trash_and_way_back(area, tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(tmp_path / "trash"))
    root = area.app.state.studio.videos.root
    ordered = order(area, length=1)
    one(area, ordered["id"], "done")
    where = f"{videos.ENDPOINT}/{ordered['id']}"
    assert area.patch(where, json={"title": "Mein See: Morgen", "favorite": True}).json()["favorite"]
    assert area.delete(where).status_code == 200
    assert listed(area)["videos"] == [] and listed(area)["trash"] == 1
    assert not list(root.glob("*.mp4")) and len(list((root / "trash").glob("*.mp4"))) == 1
    trashed = area.get(videos.ENDPOINT + "?trash=1").json()["videos"][0]
    assert area.get(trashed["url"]).status_code == 200  # it can still be looked at
    assert area.post(where + "/restore").json()["deleted_at"] is None
    assert listed(area)["videos"][0]["title"] == "Mein See: Morgen"
    area.delete(where)
    assert area.delete(where + "?forever=1").status_code == 200
    assert not list(root.rglob("*.mp4")) and area.get(where + "/file").status_code == 404
    gone = list((tmp_path / "trash").rglob("*.mp4"))
    assert len(gone) == 1 and gone[0].parent.name.startswith("Mein See Morgen")


def test_the_deadline_of_the_trash_counts_for_videos_too(client, tmp_path, monkeypatch):
    """A day after the notice an old one leaves Studio, into the Trash of the computer; kept ones start over."""
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(tmp_path / "trash"))
    studio = client.app.state.studio
    area, now = studio.videos, datetime.now().astimezone()
    old, new = cut(client, tmp_path, "Alt"), cut(client, tmp_path, "Neu")
    for video in (old, new):
        client.delete(f"{videos.ENDPOINT}/{video}")
    area.rows[old]["deleted_at"] = (now - timedelta(days=40)).isoformat()
    assert area.expire(None) == (0, 0) and studio.trash_due() is None
    client.patch("/api/einstellungen", json={"papierkorb_tage": 90})
    assert area.expire(30, now) == (1, 0) and area.expire(30, now + timedelta(hours=23)) == (0, 0)
    due = studio.trash_due()
    assert due is None or due["videos"] == 1
    assert client.post("/api/papierkorb/behalten").json() == {"count": 1}
    assert area.expire(30, now + timedelta(hours=25)) == (0, 0) and area.due(30) == []
    later = now + timedelta(days=31)
    assert area.expire(30, later) == (2, 0) and len(area.due(30)) == 2
    area.load()  # the notice survives a restart
    client.post(f"{videos.ENDPOINT}/{new}/restore")
    assert area.expire(30, later + timedelta(hours=25)) == (0, 1)
    assert [v["title"] for v in listed(client)["videos"]] == ["Neu"] and not listed(client)["trash"]
    assert len(list((tmp_path / "trash").rglob("*.mp4"))) == 1


def test_what_is_over_the_deadline_goes_when_the_person_sets_it(client, tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(tmp_path / "trash"))
    studio = client.app.state.studio
    ids = [cut(client, tmp_path, str(n)) for n in range(2)]
    for video in ids:
        client.delete(f"{videos.ENDPOINT}/{video}")
    studio.videos.rows[ids[0]]["deleted_at"] = (datetime.now().astimezone() - timedelta(days=40)).isoformat()
    client.patch("/api/einstellungen", json={"papierkorb_tage": 30})
    assert [v["id"] for v in client.get(videos.ENDPOINT + "?trash=1").json()["videos"]] == [ids[1]]


def cut(client, tmp_path, title):
    """A finished video in the list, without a model."""
    path = tmp_path / "cut.mp4"
    clip(path, 24, size=(320, 180))
    return client.post(f"{videos.ENDPOINT}/file?title={title}", content=path.read_bytes()).json()["id"]


def places(root):
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def test_forever_without_a_trash_on_this_drive_loses_nothing(client, tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(tmp_path / "trash"))
    rename = platform_support.rename

    def other_drive(source, target):
        if target.is_relative_to(tmp_path / "trash"):
            raise OSError(errno.EXDEV, "another drive")
        rename(source, target)
    monkeypatch.setattr(platform_support, "rename", other_drive)
    root, video = client.app.state.studio.videos.root, cut(client, tmp_path, "See")
    client.delete(f"{videos.ENDPOINT}/{video}")
    assert client.delete(f"{videos.ENDPOINT}/{video}?forever=1").status_code == 200
    kept = f".trash/See {video[:4]}/{video}"
    assert places(root) == [kept + end for end in (".jpg", ".json", ".mp4")]
    assert not videos.Videos(client.app.state.studio).rows
    # a backup leaves this Trash out, and a restore leaves it alone
    cut(client, tmp_path, "Berg")
    settings = client.app.state.studio.settings
    assert not any(".trash" in name for name in backup.content(settings))
    backup.create(settings, tmp_path / "copy")
    backup.stage_restore(settings, tmp_path / "copy")
    backup.apply_pending(settings)
    assert kept + ".mp4" in places(root)


@pytest.mark.parametrize("step", ["trash", "restore", "forever", "system"])
def test_a_video_that_is_open_somewhere_stays_whole(client, tmp_path, monkeypatch, step):
    """Windows moves no file that a player still has open."""
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(tmp_path / "trash"))
    studio, video = client.app.state.studio, cut(client, tmp_path, "See")
    where = f"{videos.ENDPOINT}/{video}"
    if step != "trash":
        client.delete(where)
    before, replace = places(studio.videos.root), videos.replace

    def in_use(source, target):
        if source.suffix == ".mp4" or source.is_dir():
            raise PermissionError(13, "in use")
        replace(source, target)
    with monkeypatch.context() as patch:
        if step == "system":
            patch.setattr(platform_support, "rename", in_use)
        else:
            patch.setattr(videos, "replace", in_use)
        answer = client.post(where + "/restore") if step == "restore" else client.delete(where + ("" if step == "trash" else "?forever=1"))
        assert answer.status_code == 409 and "schließ es" in answer.json()["detail"]
    assert places(studio.videos.root) == before and not [p for p in studio.videos.root.iterdir() if p.is_dir() and p.name != "trash"]
    for rows in (studio.videos.rows, videos.Videos(studio).rows):
        assert rows[video]["state"] == "done" and bool(rows[video].get("deleted_at")) == (step != "trash")
    assert client.delete(where + "?forever=1").status_code == 200 and not places(studio.videos.root)


def test_a_full_disk_does_not_keep_a_video_from_the_trash(client, tmp_path, monkeypatch):
    studio, video = client.app.state.studio, cut(client, tmp_path, "See")

    def full(*args, **more):
        raise OSError(errno.ENOSPC, "full")
    with monkeypatch.context() as patch:
        patch.setattr(videos, "write_json", full)
        assert client.delete(f"{videos.ENDPOINT}/{video}").status_code == 200
    assert videos.Videos(studio).rows[video]["deleted_at"]  # the note does not say it, the folder does


def test_an_order_waits_until_the_disk_has_space_again(area, monkeypatch):
    write, full = videos.write_json, [True]

    def note(path, row):
        if full and row["state"] == "running":
            raise OSError(errno.ENOSPC, "full")
        write(path, row)
    monkeypatch.setattr(videos, "RETRY", (.05, .05, .05, .05, .05))
    monkeypatch.setattr(videos, "write_json", note)
    clip = order(area, length=1)
    assert wait_for(lambda: one(area, clip["id"], "waiting", "running")["hold"] == i18n.msg("videos.disk"))
    assert not area.asked
    full.clear()
    assert one(area, clip["id"], "done", "failed", "stopped")["state"] == "done"


def test_a_restored_backup_brings_a_video_back_from_the_trash_and_starts_nothing(client, tmp_path):
    studio, video = client.app.state.studio, cut(client, tmp_path, "See")
    root = studio.videos.root
    base = dict(kind="clip", title="x", prompt="x", size="832x512", parts=5, frames=49, length=10, model="m", created_at=videos.now_iso())
    for name, state in (("a", "waiting"), ("b", "running")):
        (root / f"{name * 16}.json").write_text(json.dumps({**base, "state": state}))
    backup.create(studio.settings, tmp_path / "copy")
    client.delete(f"{videos.ENDPOINT}/{video}")
    backup.stage_restore(studio.settings, tmp_path / "copy")
    backup.apply_pending(studio.settings)
    rows = videos.Videos(studio).rows
    assert rows[video]["deleted_at"] is None and studio.videos.film(rows[video]).parent == root
    assert rows["a" * 16]["state"] == rows["b" * 16]["state"] == "stopped"


def test_sent_pictures_go_after_a_day_and_into_no_backup(client):
    studio = client.app.state.studio
    old, new = (upload(client, picture()) for _ in range(2))
    path = studio.videos.root / f"{old}.upload"
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime - 90000))
    assert not any(name.endswith(".upload") for name in backup.content(studio.settings))
    upload(client, picture())
    assert not path.exists() and (studio.videos.root / f"{new}.upload").is_file()


def test_finished_parts_stay_when_the_memory_never_does(area, monkeypatch):
    studio = area.app.state.studio
    render, tries = studio.render_media, []

    async def short(body, cancel, report):
        if area.asked:
            tries.append(1)
            raise creative.Later("Zu wenig Speicher", memory=True)
        return await render(body, cancel, report)
    monkeypatch.setattr(studio, "render_media", short)
    done = one(area, order(area, length=4)["id"], "done", "failed")
    assert done["state"] == "done" and "1 von 2" in done["note"] and "Zu wenig Speicher" in done["note"]
    assert len(tries) == videos.REFUSALS


def test_a_restart_goes_on_but_not_forever(area):
    studio = area.app.state.studio
    root = studio.videos.root
    root.mkdir(parents=True, exist_ok=True)
    base = dict(kind="clip", title="x", prompt="x", size="832x512", parts=1, frames=33, length=1, model="m", created_at=videos.now_iso())
    old = (videos.datetime.now().astimezone() - timedelta(days=3)).isoformat()
    for name, more in {"a": dict(state="waiting"), "b": dict(state="running", tried=1), "c": dict(state="running", tried=2),
                       "d": dict(state="waiting", created_at=old), "e": dict(state="done", suffix=".mp4")}.items():
        (root / f"{name * 16}.json").write_text(json.dumps({**base, **more}))
    (root / "broken.json").write_text("{")
    rows = videos.Videos(studio).rows
    assert {k[0]: v["state"] for k, v in rows.items()} == {"a": "waiting", "b": "waiting", "c": "stopped", "d": "stopped", "e": "failed"}


def song(seconds=2):
    data = io.BytesIO()
    with wave.open(data, "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", ""))
        file.writeframes((np.sin(np.arange(16000 * seconds) / 8) * 12000).astype("<i2").tobytes())
    return data.getvalue()


def test_film_from_pictures_needs_no_model(client, monkeypatch):
    monkeypatch.setitem(picture_film.SIZES, "1920x1080", (320, 180))
    awake = []
    monkeypatch.setattr(client.app.state.studio.keep_awake, "hold", lambda reason: awake.append(reason) or contextlib.nullcontext())
    shots = ["upload:" + upload(client, picture((200, 0, 0))), "upload:" + upload(client, picture((0, 0, 200), (400, 900)))]
    music = client.post(videos.ENDPOINT + "/music", content=song()).json()
    assert music["seconds"] == 2
    assert client.post(videos.ENDPOINT + "/music", content=b"noise" * 99).status_code == 422
    answer = client.post(videos.ENDPOINT + "/film", json={"images": shots, "seconds": 2, "music": music["music"], "title": "Urlaub"})
    assert answer.status_code == 201, answer.text
    done = one(client, answer.json()["id"], "done", "failed")
    assert done["state"] == "done", done
    assert awake == ["bild"]  # it may take an hour
    assert done["title"] == "Urlaub" and done["pictures"] == 2 and done["duration"] == pytest.approx(3.2, abs=.1)
    path = client.app.state.studio.videos.film({**client.app.state.studio.videos.rows[done["id"]]})
    shown = [np.asarray(frame.to_image()) for frame in picture_film.frames(path)]
    assert len(shown) == 96
    middle = [frame[80:100, 150:170].mean(axis=(0, 1)) for frame in shown]
    assert middle[5][0] > 150 > 60 > middle[5][2] and middle[-5][2] > 150 > 60 > middle[-5][0]
    assert 40 < middle[48][0] < 160 and 40 < middle[48][2] < 160  # in between both are there
    with av.open(str(path)) as source:
        sound = np.concatenate([f.to_ndarray() for f in source.decode(source.streams.audio[0])], axis=1)
    assert np.abs(sound[:, 24000:48000]).max() > .2  # the song is repeated ...
    assert np.abs(sound[:, -3000:]).max() < .1  # ... and ends quietly
    # again needs nothing from outside
    again = client.post(f"{videos.ENDPOINT}/{done['id']}/again").json()
    assert one(client, again["id"], "done", "failed")["state"] == "done"
    assert client.post(videos.ENDPOINT + "/film", json={"images": ["gone"]}).status_code == 404
    assert client.post(videos.ENDPOINT + "/film", json={"images": shots * 30, "seconds": 30}).status_code == 422


@pytest.mark.parametrize("pictures, seconds, fade, frames", [
    (1, 1.5, True, 45), (1, 4, True, 120), (2, 1.5, True, 68), (4, 1.5, True, 114), (3, 1.5, False, 135), (3, 2, True, 132)])
def test_a_film_is_as_long_as_it_says(client, monkeypatch, pictures, seconds, fade, frames):
    monkeypatch.setitem(picture_film.SIZES, "1920x1080", (64, 36))
    shots = ["upload:" + upload(client, picture((60 * n, 200, 0), (160, 90))) for n in range(pictures)]
    answer = client.post(videos.ENDPOINT + "/film", json={"images": shots, "seconds": seconds, "fade": fade, "motion": False})
    assert answer.status_code == 201, answer.text
    assert client.app.state.studio.videos.rows[answer.json()["id"]]["duration"] == round(frames / 30, 1)
    done = one(client, answer.json()["id"], "done", "failed")
    assert done["state"] == "done" and done["duration"] == round(frames / 30, 2)
    path = client.app.state.studio.videos.film(client.app.state.studio.videos.rows[done["id"]])
    red = [np.asarray(frame.to_image())[18, 32, 0].astype(int) for frame in picture_film.frames(path)]
    assert len(red) == frames
    if fade:  # every picture is there on its own for a moment, and nothing jumps on the way to the next one
        assert np.abs(np.diff(red)).max(initial=0) < 12
        assert all(min(abs(value - 60 * n) for value in red) < 6 for n in range(pictures))


def test_only_a_template_has_a_strength(area, monkeypatch):
    drawn, text_only = listed(area)["models"]
    assert drawn["template"] is True and text_only["template"] is False
    token = upload(area, picture())
    rows = area.app.state.studio.videos.rows
    assert rows[order(area, length=1, picture=token, strength=.4)["id"]]["strength"] == .4
    # stable-diffusion.cpp begins with the picture itself, whatever the strength says
    item = SimpleNamespace(name="wan-2.2-ti2v-5b-sdcpp", kind="video", text_only=False)

    async def offered():
        return [item]
    monkeypatch.setattr(area.app.state.studio, "render_options", offered)
    model, = listed(area)["models"]
    assert model["template"] is False
    drawn = order(area, length=1, picture=token, strength=.4)
    assert rows[drawn["id"]]["strength"] is None
    rows[drawn["id"]]["strength"] = .4  # an earlier version noted it all the same
    assert area.app.state.studio.videos.view(rows[drawn["id"]])["strength"] is None


def tone(path, kind, codec, rate=44100, picture=False):
    """Two seconds of a tone (at least one block) in a file of this kind."""
    with av.open(str(path), mode="w", format=kind) as target:
        if picture:
            shown = target.add_stream("libx264", rate=1)
            shown.cctx.width, shown.cctx.height, shown.cctx.pix_fmt = 64, 48, "yuv420p"
        track = target.add_stream(codec, rate=rate)
        track.cctx.layout = "stereo"
        if picture:
            for i in range(2):
                frame = av.VideoFrame.from_image(Image.new("RGB", (64, 48)))
                frame.pts = i
                target.mux(shown.encode(frame))
            target.mux(shown.encode())
        fit = av.AudioResampler(format=track.cctx.format.name, layout="stereo", rate=rate, frame_size=track.cctx.frame_size or 1024)
        wave_ = np.repeat((np.sin(np.arange(max(rate * 2, 4096)) / 20) * 12000).astype("<i2"), 2)
        frame = av.AudioFrame.from_ndarray(wave_.reshape(1, -1), format="s16", layout="stereo")
        frame.sample_rate, frame.pts = rate, 0
        for part in [*fit.resample(frame), *fit.resample(None)]:
            target.mux(track.encode(part))
        target.mux(track.encode())
    return path


@pytest.mark.parametrize("kind, codec, rate", [
    ("mp3", "libmp3lame", 44100), ("ipod", "aac", 44100), ("ipod", "alac", 44100), ("mov", "aac", 48000), ("wav", "pcm_s16le", 44100),
    ("wav", "pcm_s24le", 96000), ("ogg", "libopus", 48000), ("ogg", "flac", 44100), ("flac", "flac", 44100), ("flac", "flac", 192000),
    ("adts", "aac", 44100), ("aiff", "pcm_s16be", 44100), ("caf", "pcm_s16le", 44100), ("webm", "libopus", 48000), ("au", "pcm_s16be", 8000)])
def test_every_kind_of_song_the_page_offers_is_read(tmp_path, kind, codec, rate):
    path = tone(tmp_path / "song", kind, codec, rate)
    cover = b"ID3\x04\0\0" + bytes([0, 0, 8, 0]) + b"\0" * 1024
    if kind in ("mp3", "flac", "adts"):  # a tag in front, and an MP3 that begins with something else
        path.write_bytes(cover + (b"\0" * 999 if kind == "mp3" else b"") + path.read_bytes())
    with film.sound(path) as source:
        assert source.duration / av.time_base == pytest.approx(2, abs=.6)
    sound = picture_film._music(path, 2)
    assert sound.shape == (2, 96000) and .2 < np.abs(sound[:, 9000:20000]).max() < .5


def test_a_song_that_is_a_list_opens_no_other_file(client):
    token = client.post(videos.ENDPOINT + "/music", content=song()).json()["music"]
    listed_song = f"ffconcat version 1.0\nfile {token}.upload\n".encode()
    answer = client.post(videos.ENDPOINT + "/music", content=listed_song)
    assert answer.status_code == 422 and answer.json()["detail"] == videos.msg("videos.music")
    assert client.post(videos.ENDPOINT + "/music", content=b"#EXTM3U\n#EXTINF:9,\nother.mp3\n").status_code == 422


@pytest.mark.parametrize("rate", [1, 25])
def test_sound_with_a_few_samples_a_second_does_not_grow_to_gigabytes(client, tmp_path, rate):
    small = tone(tmp_path / "small.flac", "flac", "flac", rate)
    assert client.post(videos.ENDPOINT + "/music", content=small.read_bytes()).status_code == 422
    with pytest.raises(film.MediaError):
        picture_film._music(small, 4)


def test_the_sound_of_a_clip_does_not_grow_either(tmp_path):
    clip_ = tone(tmp_path / "small.mkv", "matroska", "flac", 25, picture=True)
    with pytest.raises(film.MediaError):
        temporal.reference_audio(clip_)
    with film.opened(clip_) as source, pytest.raises(film.MediaError):
        list(film.packets(source, source.streams.video[0]))


def test_a_frame_of_sound_is_checked_even_if_the_file_says_something_else():
    film.check_sound(SimpleNamespace(sample_rate=8000, samples=65535))
    for rate, samples in ((25, 4096), (2_000_000_000, 4096), (8000, 200_000_000)):
        with pytest.raises(film.MediaError):
            film.check_sound(SimpleNamespace(sample_rate=rate, samples=samples))


def test_going_on_from_a_video_keeps_to_the_limits_of_clips(area, monkeypatch, tmp_path):
    first = one(area, order(area, length=1)["id"], "done")
    monkeypatch.setattr(film, "MAX_PIXELS", 832 * 512 - 1)
    answer = area.post(videos.ENDPOINT, json={"prompt": "on", "length": 1, "from_video": first["id"]})
    assert answer.status_code == 422 and answer.json()["detail"] == videos.msg("film.pixels")
    with pytest.raises(film.MediaError):
        picture_film.join([tmp_path / "made-1.mp4"] * 2, tmp_path / "all.mp4")


def test_a_film_of_exactly_ten_minutes_can_go_on(tmp_path):
    path = tmp_path / "long.mp4"
    clip(path, 1201, size=(64, 48), fps=2)  # its sound ends a moment later than its picture
    assert picture_film.last_frame(path).size == (64, 48)
    assert picture_film.facts(path)["duration"] == 600.5
    clip(path, 604, size=(64, 48), fps=1)
    with pytest.raises(film.MediaError):
        picture_film.last_frame(path)


def test_a_video_is_the_template_for_the_next_one(area):
    token = area.post(videos.ENDPOINT + "/picture", content=picture((10, 200, 10))).json()["picture"]
    first = area.post(videos.ENDPOINT, json={"prompt": "A meadow", "length": 2, "picture": token}).json()
    first = one(area, first["id"], "done")
    began = area.get(first["start_url"])
    assert began.status_code == 200 and began.headers["content-type"] == "image/png"
    second = area.post(videos.ENDPOINT, json={"prompt": "A meadow in the wind", "length": 2, "start_of": first["id"]}).json()
    assert area.get(one(area, second["id"], "done")["start_url"]).content == began.content

    film = area.post(videos.ENDPOINT + "/film", json={"images": ["upload:" + token], "seconds": 2, "motion": False, "size": "1080x1080"}).json()
    film = one(area, film["id"], "done")
    recipe = film["film"]
    assert recipe["seconds"] == 2 and not recipe["motion"] and not recipe["music"]
    assert recipe["images"][0]["id"] == f"own:{film['id']}:0" and area.get(recipe["images"][0]["url"]).status_code == 200
    longer = area.post(videos.ENDPOINT + "/film", json={"images": [recipe["images"][0]["id"]] * 2, "seconds": 2, "size": "1080x1080"}).json()
    assert one(area, longer["id"], "done")["pictures"] == 2
    for wrong in ("own:../../x:0", f"own:{film['id']}:7", "upload:nothing"):
        assert area.post(videos.ENDPOINT + "/film", json={"images": [wrong], "seconds": 2}).status_code == 404
    assert area.post(videos.ENDPOINT + "/film", json={"images": ["upload:" + token], "seconds": 2, "music_of": film["id"]}).status_code == 404


def test_a_cut_film_joins_the_list(client, tmp_path):
    path = tmp_path / "cut.mp4"
    clip(path, 48, size=(320, 180))
    kept = client.post(videos.ENDPOINT + "/file?title=Schnitt", content=path.read_bytes())
    assert kept.status_code == 201 and kept.json()["duration"] == 2 and kept.json()["poster"]
    assert client.post(videos.ENDPOINT + "/file", content=b"0" * 5000).status_code == 422
    assert [v["title"] for v in listed(client)["videos"]] == ["Schnitt"]
    assert client.post(f"{videos.ENDPOINT}/{kept.json()['id']}/again").status_code == 409
    long = client.post(videos.ENDPOINT + "/file", params={"title": "Waves roll slowly onto a wide sandy beach in warm evening light, seen from above"}, content=path.read_bytes())
    assert long.json()["title"] == "Waves roll slowly onto a wide sandy beach in warm evening …"


def test_idea_becomes_a_description(client, fake_llm):
    fake_llm.script = ["Prompt: ", "A quiet lake. The camera moves in slowly."]
    answer = client.post(videos.ENDPOINT + "/idea", json={"text": "See am Morgen"})
    assert answer.json() == {"prompt": "A quiet lake. The camera moves in slowly."}
    assert client.post(videos.ENDPOINT + "/idea", json={"text": " "}).status_code == 422


def test_policy_and_backup(area, monkeypatch, tmp_path):
    done = one(area, order(area, length=1)["id"], "done")
    trashed = one(area, order(area, length=1)["id"], "done")
    area.delete(f"{videos.ENDPOINT}/{trashed['id']}")
    names = backup.content(area.app.state.studio.settings)
    assert any(name.endswith(done["id"] + ".mp4") for name in names)
    assert not any(trashed["id"] in name for name in names)  # like the pictures in the trash
    monkeypatch.setattr(enterprise, "tool_allowed", lambda name: False)
    assert listed(area)["blocked"] and listed(area)["models"] == []
    assert area.post(videos.ENDPOINT, json={"prompt": "x"}).status_code == 403
    assert area.post(videos.ENDPOINT + "/film", json={"images": ["a"]}).status_code == 403


def test_join_keeps_every_frame_once(tmp_path):
    parts = []
    for n in range(3):
        parts.append(tmp_path / f"{n}.mp4")
        clip(parts[-1], 9, 60 * n, (64, 48), Fraction(16))
    picture_film.join(parts, tmp_path / "all.mp4")
    facts = picture_film.facts(Path(tmp_path / "all.mp4"))
    assert facts == {"width": 64, "height": 48, "duration": round(25 / 16, 2)}
