"""The film of the timeline, written by the server: what is seen and heard when, and the orders for it."""
import contextlib
import io
import json
import wave

import av
import numpy as np
import pytest
from conftest import wait_for
from PIL import Image

from studio_server import cut_film, enterprise, film, picture_film, videos

RED, GREEN, BLUE = (200, 40, 40), (40, 170, 60), (40, 50, 200)


def clip(path, color, seconds, size=(320, 180), fps=24, sound=None):
    """One color; `sound`: (loudness, channels) of a tone below it."""
    with av.open(str(path), mode="w", format="mp4") as target:
        track = picture_film._writer(target, size, fps, 2_000_000)
        if sound:
            audio = target.add_stream("aac", rate=44100)
            audio.cctx.layout = "stereo" if sound[1] == 2 else "mono"
        for i in range(round(seconds * fps)):
            frame = film.video_frame(Image.new("RGB", size, color))
            frame.pts = i
            target.mux(track.encode(frame))
        target.mux(track.encode())
        if sound:
            tone = np.tile(np.sin(np.arange(round(seconds * 44100)) / 10) * sound[0], (sound[1], 1)).astype(np.float32)
            for at in range(0, tone.shape[1], 1024):
                part = av.AudioFrame.from_ndarray(np.ascontiguousarray(tone[:, at:at + 1024]), format="fltp", layout=audio.cctx.layout.name)
                part.sample_rate, part.pts = 44100, at
                target.mux(audio.encode(part))
            target.mux(audio.encode())
    return path


def song(path, seconds, loud=.5):
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", ""))
        file.writeframes((np.sin(np.arange(round(16000 * seconds)) / 8) * loud * 32767).astype("<i2").tobytes())
    return path


def edit(source, start, end, at, video=True, **more):
    return dict(source=source, video=video, start=start, end=end, at=at, **more)


def made(tmp_path, sources, drawn=(), **cut):
    order = cut_film.Cut(**{"width": 320, "height": 180, **cut})
    output = tmp_path / "film.mp4"
    cut_film.make(order, list(sources), list(drawn), output, cancelled=lambda: False, progress=lambda done, total: None)
    with av.open(str(output)) as source:
        fps = source.streams.video[0].average_rate
        pictures = [film.picture(frame) for frame in source.decode(source.streams.video[0])]
    with av.open(str(output)) as source:
        tracks = source.streams.audio
        sound = np.concatenate([part.to_ndarray() for part in source.decode(tracks[0])], axis=1) if tracks else None
    return pictures, sound, fps


def near(picture, color, at=(160, 90), by=8):
    return max(abs(a - b) for a, b in zip(picture.getpixel(at), color, strict=True)) <= by


def test_every_clip_is_seen_at_its_time_and_a_gap_is_black(tmp_path):
    red, blue = clip(tmp_path / "red.mp4", RED, 3), clip(tmp_path / "blue.mp4", BLUE, 2)
    pictures, sound, fps = made(tmp_path, [red, blue], duration=4, edits=[edit(0, 1, 2.5, 0), edit(1, 0, 1.5, 2.5)])
    assert fps == 24 and len(pictures) == 96 and sound is None  # the rate of the clips: no picture twice
    assert near(pictures[0], RED) and near(pictures[35], RED)
    assert near(pictures[36], cut_film.BLACK) and near(pictures[59], cut_film.BLACK)
    assert near(pictures[60], BLUE) and near(pictures[95], BLUE)


def test_clips_with_different_rates_make_a_film_with_thirty_pictures_a_second(tmp_path):
    sources = [clip(tmp_path / "a.mp4", RED, 1, fps=24), clip(tmp_path / "b.mp4", BLUE, 1, fps=16)]
    pictures, _, fps = made(tmp_path, sources, duration=2, edits=[edit(0, 0, 1, 0), edit(1, 0, 1, 1)])
    assert fps == 30 and len(pictures) == 60


def test_a_part_from_the_middle_begins_with_its_own_picture(tmp_path):
    path = tmp_path / "steps.mp4"
    with av.open(str(path), mode="w", format="mp4") as target:
        track = picture_film._writer(target, (64, 64), 10, 2_000_000)
        for i in range(40):
            frame = film.video_frame(Image.new("RGB", (64, 64), (i * 6, 100, 100)))
            frame.pts = i
            target.mux(track.encode(frame))
        target.mux(track.encode())
    shown = cut_film.Shown(path, cut_film.Edit(**edit(0, 2.3, 3, 0)))
    assert [round(shown.picture(shown.at(time)).getpixel((30, 30))[0] / 6) for time in (2.3, 2.39, 2.4, 2.95)] == [23, 23, 24, 29]
    shown.close()


def test_a_crossfade_a_wipe_and_a_movement(tmp_path):
    red, blue = clip(tmp_path / "red.mp4", RED, 2), clip(tmp_path / "blue.mp4", BLUE, 2)
    pictures, _, _ = made(tmp_path, [red, blue], duration=3, edits=[edit(0, 0, 2, 0), edit(1, 0, 2, 1, motion=dict(seconds=1))])
    assert near(pictures[36], [round((a + b) / 2) for a, b in zip(RED, BLUE, strict=True)], by=10)
    pictures, _, _ = made(tmp_path, [red, blue], duration=3, edits=[edit(0, 0, 2, 0), edit(1, 0, 2, 1, motion=dict(seconds=1, transition="wipe"))])
    assert near(pictures[36], BLUE, (100, 90)) and near(pictures[36], RED, (220, 90))
    keys = [dict(time=0, x=0, y=0, zoom=.5, opacity=1), dict(time=2, x=25, y=0, zoom=.5, opacity=1)]
    pictures, _, _ = made(tmp_path, [red], duration=2, edits=[edit(0, 0, 2, 0, motion=dict(keys=keys))])
    assert near(pictures[0], RED) and near(pictures[0], cut_film.BLACK, (60, 90)) and near(pictures[0], cut_film.BLACK, (160, 20))
    assert near(pictures[47], RED, (270, 90)) and near(pictures[47], cut_film.BLACK, (100, 90))


def test_another_shape_is_shown_whole(tmp_path):
    tall = clip(tmp_path / "tall.mp4", GREEN, 1, size=(180, 320))
    pictures, _, _ = made(tmp_path, [tall], duration=1, edits=[edit(0, 0, 1, 0)])
    assert near(pictures[5], GREEN) and near(pictures[5], cut_film.BLACK, (40, 90)) and near(pictures[5], cut_film.BLACK, (280, 90))


@pytest.mark.parametrize("name, color", [("grayscale(1)", (74, 74, 74)), ("sepia(.6)", (150, 78, 65)), ("contrast(1.15) saturate(1.25)", (245, 15, 15)),
                                         ("hue-rotate(15deg) saturate(.8)", (164, 52, 22)), ("sepia(.25) saturate(1.1)", (185, 58, 52))])
def test_looks_change_the_colors_as_in_the_preview(tmp_path, name, color):
    """The colors `recolor` of web/src/lib/looks.ts gives for the same red."""
    red = clip(tmp_path / "red.mp4", RED, .5)
    pictures, _, _ = made(tmp_path, [red], duration=.5, filter=name, edits=[edit(0, 0, .5, 0)])
    assert near(pictures[3], color, by=9), pictures[3].getpixel((160, 90))


def test_colors_do_not_jump_between_the_fast_way_and_the_other_one(tmp_path):
    source = clip(tmp_path / "c.mp4", GREEN, 1, size=(640, 360))
    drawn = tmp_path / "text.png"
    Image.new("RGBA", (320, 20), (0, 0, 0, 187)).save(drawn)
    pictures, _, _ = made(tmp_path, [source], [drawn], duration=1, edits=[edit(0, 0, 1, 0)], captions=[dict(start=.5, end=1, top=150)])
    assert near(pictures[5], pictures[18].getpixel((160, 90)), by=2) and near(pictures[5], GREEN, by=4)
    dark = pictures[18].getpixel((160, 160))
    assert dark[1] < 60 and near(pictures[5], GREEN, (160, 160))


def test_sound_keeps_its_loudness_fades_and_goes_to_its_side(tmp_path):
    quiet = clip(tmp_path / "a.mp4", RED, 2, sound=(.4, 1))
    _, sound, _ = made(tmp_path, [quiet], duration=2, edits=[edit(0, 0, 2, 0)])
    assert np.abs(sound[:, 24000:72000]).max() == pytest.approx(.4, abs=.04)  # one channel is not made quieter
    _, sound, _ = made(tmp_path, [quiet], duration=2, edits=[edit(0, 0, 2, 0, fade=1, pan=-1, gain=2)])
    assert np.abs(sound[1]).max() < .02
    left = np.abs(sound[0])
    assert left[:4800].max() < .12 and left[40000:56000].max() > .7 and left[-4800:].max() < .12


def test_a_song_ends_with_the_film_and_too_much_sound_is_brought_down(tmp_path):
    red = clip(tmp_path / "red.mp4", RED, 3)
    music = song(tmp_path / "song.wav", 20)
    pictures, sound, _ = made(tmp_path, [red, music], duration=3, edits=[edit(0, 0, 3, 0), edit(1, 0, 20, 0, video=False)])
    assert len(pictures) == 72 and sound.shape[1] < 3.1 * 48000
    assert np.abs(sound[:, 48000:60000]).max() > .4 and np.abs(sound[:, -2400:]).max() < .05
    _, sound, _ = made(tmp_path, [red, music], duration=3, edits=[edit(0, 0, 3, 0), *(edit(1, 0, 3, 0, video=False, gain=3) for _ in range(2))])
    assert .9 < np.abs(sound).max() < 1.05


def test_a_sound_begins_where_it_was_put(tmp_path):
    red = clip(tmp_path / "red.mp4", RED, 3)
    _, sound, _ = made(tmp_path, [red, song(tmp_path / "song.wav", 2)], duration=3, edits=[edit(0, 0, 3, 0), edit(1, .5, 1.5, 1, video=False)])
    loud = np.abs(sound[0])
    assert loud[:47000].max() < .02 and loud[49000:95000].max() > .4 and loud[98000:].max() < .02


# ---- orders ----------------------------------------------------------------------------------------
def body(sources, drawn=(), title="", **cut):
    cut = {"width": 320, "height": 180, "duration": 2, **cut}
    head = json.dumps({"title": title, "sources": [len(data) for data in sources], "drawn": [len(data) for data in drawn], "cut": cut}).encode()
    return len(head).to_bytes(4, "little") + head + b"".join((*sources, *drawn))


def ordered(client, *args, **cut):
    answer = client.post(videos.ENDPOINT + "/cut", content=body(*args, **cut))
    assert answer.status_code == 201, answer.text
    return answer.json()


def one(client, video_id, *states):
    found = {}

    def there():
        found.update(next((v for v in client.get(videos.ENDPOINT).json()["videos"] if v["id"] == video_id), {}))
        return found.get("state") in states
    assert wait_for(there, 20), found
    return found


def left(client, video_id):
    return sorted(path.name.removeprefix(video_id) for path in client.app.state.studio.videos.root.glob(video_id + ".*"))


@pytest.fixture
def red(tmp_path):
    return clip(tmp_path / "red.mp4", RED, 2, sound=(.4, 2)).read_bytes()


def test_a_cut_film_is_made_in_the_background_and_joins_the_videos(client, red, tmp_path, monkeypatch):
    awake = []
    monkeypatch.setattr(client.app.state.studio.keep_awake, "hold", lambda reason: awake.append(reason) or contextlib.nullcontext())
    drawn = io.BytesIO()
    Image.new("RGBA", (320, 30), (0, 0, 0, 187)).save(drawn, "PNG")
    order = ordered(client, [red, song(tmp_path / "s.wav", 9).read_bytes()], [drawn.getvalue()], title="Strand", edits=[edit(0, 0, 2, 0), edit(1, 0, 9, 0, video=False)],
                    captions=[dict(start=0, end=1, top=140)])
    assert order["cut"] and order["kind"] == "film" and order["title"] == "Strand"
    done = one(client, order["id"], "done", "failed")
    assert done["state"] == "done", done
    assert done["duration"] == 2 and (done["width"], done["height"]) == (320, 180) and done["type"] == "video/mp4" and done["poster"]
    assert awake == ["bild"]
    assert left(client, done["id"]) == [".jpg", ".json", ".mp4"]  # the clips it was made from are not kept twice
    assert client.post(f"{videos.ENDPOINT}/{done['id']}/again").status_code == 409
    with av.open(io.BytesIO(client.get(done["url"]).content)) as source:
        assert source.streams.audio and source.duration == pytest.approx(2_000_000, abs=60_000)
    with Image.open(io.BytesIO(client.get(f"{videos.ENDPOINT}/{done['id']}/last").content)) as last:
        assert near(last.convert("RGB"), RED, (last.width // 2, last.height // 3), by=14)


def test_a_stopped_film_keeps_its_clips_for_another_try(client, red, monkeypatch):
    real, stopped = cut_film.make, []

    def waits(*args, cancelled, progress):
        if stopped:
            return real(*args, cancelled=cancelled, progress=progress)
        assert wait_for(cancelled, 20)
        raise picture_film.Cancelled
    monkeypatch.setattr(cut_film, "make", waits)
    order = ordered(client, [red], edits=[edit(0, 0, 2, 0)])
    one(client, order["id"], "running")
    view = client.post(f"{videos.ENDPOINT}/{order['id']}/stop").json()
    assert view["stopping"] or view["state"] == "stopped"
    stopped.append(one(client, order["id"], "stopped"))
    assert not stopped[0]["stopping"] and ".0.source" in left(client, order["id"])
    again = client.post(f"{videos.ENDPOINT}/{order['id']}/again").json()
    assert again["id"] == order["id"] and again["rev"] > view["rev"]
    assert one(client, order["id"], "done", "failed")["state"] == "done"


def test_a_film_that_studio_was_quit_over_is_made_after_the_start(client, red, monkeypatch):
    studio = client.app.state.studio
    monkeypatch.setattr(studio.videos, "next", lambda kind: None)
    order = ordered(client, [red], edits=[edit(0, 0, 2, 0)])
    rows = videos.Videos(studio).rows
    assert rows[order["id"]]["state"] == "waiting" and rows[order["id"]]["recipe"]["edits"][0]["end"] == 2


def test_a_film_that_cannot_be_made_says_why(client, red):
    failed = one(client, ordered(client, [b"\0" * 4000], edits=[edit(0, 0, 2, 0)])["id"], "done", "failed")
    assert failed["state"] == "failed" and "video" in failed["error"].lower()
    order = one(client, ordered(client, [red[:len(red) // 2]], edits=[edit(0, 0, 2, 0)])["id"], "done", "failed")
    assert order["state"] == "failed" and order["error"]


@pytest.mark.parametrize("data", [b"", b"\x10\0\0\0{}", b"\xff\xff\xff\xff", body([b"abc"], edits=[edit(3, 0, 1, 0)]), body([b"abc"], edits=[]),
                                  body([b"abc"], edits=[edit(0, 0, 1, 0, video=False)]), body([b"abc"], edits=[edit(0, 0, 1, 0)], filter="url(x)"),
                                  body([b"abc"], edits=[edit(0, 0, 1, 0)], width=4096, height=4096), body([b"abc" * 9], edits=[edit(0, 0, 1, 0)])[:-9]])
def test_a_broken_order_leaves_nothing_behind(client, data):
    assert client.post(videos.ENDPOINT + "/cut", content=data).status_code == 422
    root = client.app.state.studio.videos.root
    assert not client.get(videos.ENDPOINT).json()["videos"] and not (root.is_dir() and list(root.glob("*.*")))


def test_a_policy_against_video_models_leaves_the_cut(client, red, monkeypatch):
    monkeypatch.setattr(enterprise, "tool_allowed", lambda name: False)
    assert client.post(videos.ENDPOINT + "/cut", content=body([red], edits=[edit(0, 0, 2, 0)])).status_code == 201
    assert client.post(videos.ENDPOINT + "/film", json={"images": ["x"]}).status_code == 403


def test_a_clip_and_what_it_goes_on_from_become_one(client, tmp_path):
    kept = [client.post(videos.ENDPOINT + f"/file?title={name}", content=clip(tmp_path / f"{name}.mp4", color, 2, size=size).read_bytes()).json()
            for name, color, size in (("Anfang", RED, (320, 180)), ("Mitte", GREEN, (320, 180)), ("Ende", BLUE, (180, 320)))]
    rows = client.app.state.studio.videos.rows
    assert client.post(f"{videos.ENDPOINT}/{kept[0]['id']}/join").status_code == 409
    for before, after in zip(kept, kept[1:]):
        rows[after["id"]]["follows"] = before["id"]
    order = client.post(f"{videos.ENDPOINT}/{kept[2]['id']}/join").json()
    assert order["title"] == "Anfang · am Stück" and order["cut"] and order["joins"] == kept[2]["id"]
    done = one(client, order["id"], "done", "failed")
    # the first picture of what goes on is the last one of what came before: it is there once
    assert done["state"] == "done" and (done["width"], done["height"]) == (320, 180) and done["duration"] == pytest.approx(6 - 2 / 24, abs=.05)
    client.delete(f"{videos.ENDPOINT}/{kept[1]['id']}")
    assert client.post(f"{videos.ENDPOINT}/{kept[2]['id']}/join").status_code == 409
