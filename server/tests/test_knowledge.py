"""Package "Knowledge": helper model for the prompt helper ("small may run in parallel"),
images in the chat (Qwen3.6 via mlx-vlm) and dictation with Whisper - all with fakes."""

from __future__ import annotations

import io
import json
import os
import struct
import sys
import threading
import time
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio_server.chat_images import CHAT_IMAGE_SIDE, MAX_IMAGES_IN_CONTEXT, ChatImageStore
from studio_server.dictation import (
    MAX_SECONDS,
    SAMPLE_RATE,
    DiktatError,
    clean_transcript,
    is_silent,
    read_wav,
)
from studio_server.helper import HELPER_MEMORY_BYTES, PROMPT_MAX_TOKENS, HelperError, SubprocessHelper
from studio_server.llm import flat_images, vision_capable, vision_messages

from conftest import FakeLLM, quiet_betrieb, read_sse, wait_for, mode_is, helper_pipes

GB = 1024**3
JOB = {"prompt": "Ein Leuchtturm", "preset": "entwurf", "width": 1216, "height": 896}


def open_client(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


def sse_post(client, path, body):
    with client.stream("POST", path, json=body) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


# ---- Fakes ------------------------------------------------------------------------------
class StreamingHelper:
    """Helper backend with streaming (like SubprocessHelper.stream), without a model."""

    def __init__(self, pieces=None, fail_load: Exception | None = None, delay: float = 0.0):
        self.pieces = list(pieces or ["A lighthouse ", "in thick fog, ", "warm light."])
        self.fail_load = fail_load
        self.delay = delay
        self._loaded = False
        self.calls: list[tuple[list, int]] = []
        self.unloads = 0

    @property
    def loaded(self):
        return self._loaded

    def load(self):
        if self.fail_load:
            raise self.fail_load
        self._loaded = True

    def generate(self, messages, max_tokens):
        self.load()
        return "Titel aus drei Wörtern"

    def stream(self, messages, max_tokens, on_delta, stop=None):
        self.load()
        self.calls.append((messages, max_tokens))
        text = ""
        for p in self.pieces:
            if stop is not None and stop.is_set():
                return {"text": text, "tokens": len(text.split()), "stopped": True}
            if self.delay:
                time.sleep(self.delay)
            text += p
            on_delta(p)
        return {"text": text, "tokens": 12, "stopped": False}

    def unload(self):
        self.unloads += 1
        self._loaded = False


class FakeWhisper:
    def __init__(self, text="Ein Leuchtturm im Nebel, bitte warmes Licht."):
        self.text = text
        self._loaded = False
        self.calls: list[tuple[int, str | None]] = []

    @property
    def loaded(self):
        return self._loaded

    def load(self):
        self._loaded = True

    def generate(self, messages, max_tokens):  # pragma: no cover - never used
        raise HelperError("nein")

    def transcribe(self, pcm, language):
        self.load()
        self.calls.append((len(pcm), language))
        return {"text": self.text, "seconds": 0.4}

    def unload(self):
        self._loaded = False


class FakeVisionLLM(FakeLLM):
    """Fake Qwen with image mode: load(vision=True) loads "via mlx-vlm"."""

    def __init__(self, log=None):
        super().__init__(log)
        self.mode = None

    def vision_available(self):
        return True

    def load(self, vision: bool = False):
        if vision:
            if self.loaded and self.mode != "vision":
                self.unload()
            self.log.append("llm.load.vision")
            self.loaded = True
            self.mode = "vision"
            return
        super().load()
        self.mode = self.mode or "text"

    def unload(self):
        super().unload()
        self.mode = None


def wav_bytes(seconds: float = 1.0, amplitude: int = 8000, rate: int = SAMPLE_RATE, channels: int = 1) -> bytes:
    n = int(seconds * rate)
    frames = b"".join(struct.pack("<h", amplitude if (i // 40) % 2 else -amplitude) for i in range(n))
    if channels == 2:
        frames = b"".join(frames[i : i + 2] * 2 for i in range(0, len(frames), 2))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buf.getvalue()


def jpeg_with_gps(size=(2400, 1600)) -> bytes:
    im = Image.new("RGB", size, (200, 120, 40))
    exif = Image.Exif()
    exif[0x0112] = 6  # rotated by 90°
    exif[0x8825] = {2: (52.0, 31.0, 12.0)}  # GPS
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif.tobytes())
    return buf.getvalue()


def png_bytes(size=(320, 240)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (10, 120, 200)).save(buf, "PNG")
    return buf.getvalue()


# ---- Prompt helper through the helper model ----------------------------------------------------
def test_prompt_helper_uses_helper_when_qwen_rests(make_app, fake_llm, log):
    helper = StreamingHelper()
    app = make_app(helper_backend=helper)
    studio = app.state.studio
    with open_client(app) as client:
        assert client.get("/api/status").json()["helper"]["prompt"] == {"model": "helfer", "parallel": False}
        events = sse_post(client, "/api/prompt-helper", {"idea": "Leuchtturm im Nebel"})
        kinds = [e for e, _ in events]
        assert kinds[0] == "loading" and events[0][1]["model"] == "Qwen3.5 4B" and events[0][1]["helper"] is True
        assert "".join(d["text"] for e, d in events if e == "token") == "A lighthouse in thick fog, warm light."
        done = events[-1]
        assert done[0] == "done" and done[1]["prompt"] == "A lighthouse in thick fog, warm light."
        assert done[1]["stats"]["model"] == "Qwen3.5 4B"
        # Qwen3.6 was not loaded, the workbench was not taken
        assert "llm.load" not in log and studio.workbench.holder is None
        sent, limit = helper.calls[-1]
        assert limit == PROMPT_MAX_TOKENS and sent[1]["content"] == "Leuchtturm im Nebel"


def test_prompt_helper_runs_parallel_to_a_render(make_app, fake_engine, log):
    """"Small may run in parallel": the prompt arrives while the image is still rendering."""
    fake_engine.configure(hold_at=1)
    helper = StreamingHelper()
    app = make_app(helper_backend=helper)
    with open_client(app) as client:
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: fake_engine.holding, timeout=10)
        assert client.get("/api/status").json()["helper"]["prompt"] == {"model": "helfer", "parallel": True}
        events = sse_post(client, "/api/prompt-helper", {"idea": "Leuchtturm"})
        assert not [e for e, _ in events if e == "waiting"]
        assert events[0][1]["parallel"] is True
        assert events[-1][0] == "done" and events[-1][1]["stats"]["parallel"] is True
        # the render is still running and then finishes normally
        assert client.get(f"/api/jobs/{job['id']}").json()["state"] != "fertig"
        fake_engine.release()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig", timeout=10)
        assert "llm.load" not in log


def test_prompt_helper_prefers_loaded_qwen(make_app, fake_llm):
    helper = StreamingHelper()
    fake_llm.script = ["A fox ", "in snow."]
    app = make_app(helper_backend=helper)
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        sse_post(client, f"/api/chats/{chat['id']}/messages", {"content": "Hallo"})  # loads Qwen3.6
        assert client.get("/api/status").json()["helper"]["prompt"]["model"] == "qwen"
        events = sse_post(client, "/api/prompt-helper", {"idea": "Fuchs"})
        assert events[-1][1]["prompt"] == "A fox in snow."
        assert helper.calls == []


def test_prompt_helper_falls_back_to_qwen_when_helper_fails(make_app, fake_llm):
    helper = StreamingHelper(fail_load=HelperError("Helfer-Modell ließ sich nicht laden."))
    fake_llm.script = ["A fox ", "in snow."]
    app = make_app(helper_backend=helper)
    with open_client(app) as client:
        events = sse_post(client, "/api/prompt-helper", {"idea": "Fuchs"})
        assert events[-1][0] == "done" and events[-1][1]["prompt"] == "A fox in snow."
        assert "model" not in events[-1][1]  # Qwen3.6 wrote


def test_prompt_helper_waits_for_qwen_when_memory_is_short(make_app, settings, fake_llm):
    mem = {"available": HELPER_MEMORY_BYTES - 1, "total": 32 * GB, "pressure": "normal"}
    helper = StreamingHelper()
    fake_llm.script = ["A fox."]
    app = make_app(helper_backend=helper, betrieb=quiet_betrieb(settings.home, memory_reader=lambda: dict(mem)))
    with open_client(app) as client:
        assert app.state.studio._prompt_helper_gate() == "Zu wenig Arbeitsspeicher frei"
        events = sse_post(client, "/api/prompt-helper", {"idea": "Fuchs"})
        assert events[-1][1]["prompt"] == "A fox." and helper.calls == []


def test_render_waiting_for_memory_unloads_an_idle_helper(make_app, settings, fake_engine):
    helper = StreamingHelper()
    helper._loaded = True  # the helper is still loaded (e.g. after a prompt)
    readings = []

    def reader():
        # While the helper is loaded there is no room for the render
        free = 4 * GB if helper.loaded else 30 * GB
        readings.append(free)
        return {"available": free, "total": 32 * GB, "pressure": "normal"}

    betrieb = quiet_betrieb(settings.home, memory_reader=reader, memory_poll=0.05)
    app = make_app(helper_backend=helper, betrieb=betrieb)
    with open_client(app) as client:
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig", timeout=10)
        assert helper.unloads == 1 and readings[0] == 4 * GB


def test_helper_view_and_parallel_note_in_workbench_doc():
    from studio_server import workbench

    assert "small may run in parallel" in (workbench.__doc__ or "")


# ---- Streaming protocol of the helper process ---------------------------------------------------
FAKE_WORKER = r'''
import json, os, select, sys, time
sys.path.insert(0, {src!r})
from studio_server.helper_worker import LineReader
reader = LineReader(sys.stdin.fileno())
out = sys.stdout
def send(d):
    out.write(json.dumps(d) + "\n"); out.flush()
while True:
    req = reader.next(None)
    if req is None:
        if reader.eof: break
        continue
    if req.get("cmd") == "quit": break
    if req.get("cmd") == "load": send({{"ok": True}}); continue
    if req.get("cmd") == "generate":
        text = ""; stopped = False
        for i in range(50):
            piece = f"w{{i}} "
            text += piece
            send({{"delta": piece}})
            time.sleep(0.02)
            cmd = reader.next(0)
            if cmd is not None and cmd.get("cmd") == "stop":
                stopped = True; break
        send({{"text": text, "tokens": len(text.split()), "done": True, "stopped": stopped}})
'''


@helper_pipes
def test_subprocess_helper_streams_and_stops(tmp_path):
    src = str(Path(__file__).resolve().parents[1] / "src")
    script = tmp_path / "worker.py"
    script.write_text(FAKE_WORKER.format(src=src))
    (tmp_path / "modell").mkdir()
    helper = SubprocessHelper(tmp_path / "modell", argv=[sys.executable, "-I", str(script)])
    try:
        pieces: list[str] = []
        stop = threading.Event()

        def on_delta(t):
            pieces.append(t)
            if len(pieces) == 3:
                stop.set()

        result = helper.stream([{"role": "user", "content": "x"}], 50, on_delta, stop)
        assert result["stopped"] is True and 3 <= result["tokens"] < 50
        assert pieces == ["w0 ", "w1 ", "w2 "]  # nothing arrives after the stop
        # the process stays in step: the next run goes all the way through
        full = helper.stream([{"role": "user", "content": "y"}], 50, lambda t: None, threading.Event())
        assert full["stopped"] is False and full["tokens"] == 50
    finally:
        helper.unload()
    assert helper.proc is None


# ---- Dictation ------------------------------------------------------------------------------------
def test_read_wav_checks_format_and_length():
    pcm, seconds = read_wav(wav_bytes(1.0))
    assert seconds == 1.0 and len(pcm) == SAMPLE_RATE * 2
    with pytest.raises(DiktatError) as e:
        read_wav(wav_bytes(1.0, rate=44100))
    assert e.value.status == 415
    with pytest.raises(DiktatError) as e:
        read_wav(wav_bytes(1.0, channels=2))
    assert e.value.status == 415
    with pytest.raises(DiktatError) as e:
        read_wav(b"RIFF....nonsense")
    assert e.value.status == 415
    with pytest.raises(DiktatError) as e:
        read_wav(wav_bytes(0.1))
    assert e.value.status == 422
    with pytest.raises(DiktatError) as e:
        read_wav(wav_bytes(MAX_SECONDS + 5))
    assert e.value.status == 413


def test_silence_and_hallucinations_give_no_text():
    pcm, _ = read_wav(wav_bytes(1.0, amplitude=40))
    assert is_silent(pcm)
    assert not is_silent(read_wav(wav_bytes(1.0))[0])
    assert clean_transcript("  Untertitel im Auftrag des ZDF, 2021 ") == ""
    assert clean_transcript("Vielen Dank fürs Zuschauen!") == ""
    assert clean_transcript(" Mach  mir einen\nLeuchtturm. ") == "Mach mir einen Leuchtturm."


def test_dictation_endpoint(make_app):
    whisper = FakeWhisper()
    app = make_app(diktat_backend=whisper)
    with open_client(app) as client:
        assert client.get("/api/status").json()["diktat"] == {
            "model": "Whisper large-v3-turbo",
            "state": "unloaded",
            "available": True,
        }
        r = client.post("/api/diktat?sprache=de", content=wav_bytes(2.0), headers={"Content-Type": "audio/wav"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["text"] == "Ein Leuchtturm im Nebel, bitte warmes Licht." and body["leer"] is False
        assert body["sekunden"] == 2.0 and whisper.calls == [(2 * SAMPLE_RATE * 2, "de")]
        assert client.get("/api/status").json()["diktat"]["state"] == "ready"
        # silence: Whisper is not asked at all
        r = client.post("/api/diktat", content=wav_bytes(1.0, amplitude=20))
        assert r.json() == {"text": "", "leer": True, "sekunden": 1.0} and len(whisper.calls) == 1
        # automatic language detection
        client.post("/api/diktat?sprache=auto", content=wav_bytes(1.0))
        assert whisper.calls[-1][1] is None
        assert client.post("/api/diktat?sprache=fr", content=wav_bytes(1.0)).status_code == 422
        assert client.post("/api/diktat", content=b"kein wav").status_code == 415
        # The recording is not stored anywhere
        home = app.state.studio.settings.home
        assert not [p for p in home.rglob("*") if p.suffix in (".wav", ".pcm")]


def test_dictation_hallucination_is_dropped(make_app):
    app = make_app(diktat_backend=FakeWhisper(text="Untertitel im Auftrag des ZDF"))
    with open_client(app) as client:
        assert client.post("/api/diktat", content=wav_bytes(1.0)).json()["leer"] is True


def test_dictation_without_model_and_with_short_memory(make_app, settings):
    app = make_app()  # no Whisper folder in modelle/
    with open_client(app) as client:
        assert client.get("/api/status").json()["diktat"]["available"] is False
        r = client.post("/api/diktat", content=wav_bytes(1.0))
        from studio_server import platform_support
        from studio_server.i18n import all_langs

        if platform_support.mlx_supported():
            assert r.status_code == 409 and "Whisper" in r.json()["detail"]
        else:  # Windows/Linux (2.0): dictation needs a Mac with Apple silicon
            assert r.status_code == 409 and r.json()["detail"] in all_langs("platform.dictation_mac_only")
    mem = {"available": 1 * GB, "total": 32 * GB, "pressure": "normal"}
    app = make_app(diktat_backend=FakeWhisper(), betrieb=quiet_betrieb(settings.home, memory_reader=lambda: dict(mem)))
    with open_client(app) as client:
        r = client.post("/api/diktat", content=wav_bytes(1.0))
        assert r.status_code == 503 and "Zu wenig Arbeitsspeicher" in r.json()["detail"]


def test_dictation_body_limit(client):
    big = b"\0" * (5 * 1024 * 1024)
    assert client.post("/api/diktat", content=big).status_code == 413


# ---- Images in the chat ------------------------------------------------------------------------------
@pytest.fixture
def vision_app(make_app, settings, log, fake_engine):
    llm = FakeVisionLLM(log)

    def factory(**kw):
        from studio_server.app import create_app
        from studio_server.operations import KeepAwake

        kw.setdefault("retry_seconds", 0.05)
        kw.setdefault("tick_seconds", 0.05)
        kw.setdefault("betrieb", quiet_betrieb(settings.home))
        kw.setdefault("keep_awake", KeepAwake(enabled=False))
        kw.setdefault("engine", fake_engine.make(settings.arbeit_dir))
        return create_app(settings, llm_backend=llm, **kw)

    factory.llm = llm  # type: ignore[attr-defined]
    return factory


def upload_image(client, data, name="foto.jpg"):
    return client.post(f"/api/chatbilder?name={name}", content=data, headers={"Content-Type": "image/jpeg"})


def test_chat_image_upload_is_cleaned_and_resized(vision_app, settings):
    app = vision_app()
    with open_client(app) as client:
        assert client.get("/api/status").json()["llm"]["vision"] is True
        r = upload_image(client, jpeg_with_gps())
        assert r.status_code == 201, r.text
        meta = r.json()
        assert meta["name"] == "foto.jpg"
        # rotated according to EXIF, long edge 1024
        assert (meta["width"], meta["height"]) == (683, CHAT_IMAGE_SIDE)
        stored = settings.daten_dir / "chatbilder" / f"{meta['id']}.jpg"
        assert mode_is(stored, 0o600)
        assert mode_is(settings.daten_dir / "chatbilder", 0o700)
        data = stored.read_bytes()
        with Image.open(io.BytesIO(data)) as im:
            assert im.format == "JPEG" and not im.getexif()
        assert b"GPS" not in data
        got = client.get(f"/api/chatbilder/{meta['id']}")
        assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg"
        assert upload_image(client, b"kein bild").status_code == 422
        # attached, not sent: gone again
        assert client.delete(f"/api/chatbilder/{meta['id']}").status_code == 204
        assert not stored.exists()


def test_message_with_image_loads_vision_mode_and_passes_paths(vision_app, settings):
    app = vision_app()
    llm = vision_app.llm
    with open_client(app) as client:
        img = upload_image(client, png_bytes(), name="beleg.png").json()
        chat = client.post("/api/chats").json()
        events = sse_post(client, f"/api/chats/{chat['id']}/messages", {"content": "", "images": [img["id"]]})
        loading = [d for e, d in events if e == "loading"]
        assert loading and loading[0].get("vision") is True
        assert events[-1][0] == "done"
        call = llm.calls[-1]
        path = str(settings.daten_dir / "chatbilder" / f"{img['id']}.jpg")
        assert call["images"] == [path] and "cache" not in call
        user = llm.messages[-1][-1]
        assert user["images"] == [path] and user["content"] == "Was ist auf dem Bild zu sehen? Beschreib es kurz."
        saved = client.get(f"/api/chats/{chat['id']}").json()
        assert saved["messages"][0]["images"] == [{"id": img["id"], "name": "beleg.png", "width": 320, "height": 240}]
        # sent: can no longer be discarded, and Qwen stays in image mode for text
        assert client.delete(f"/api/chatbilder/{img['id']}").status_code == 404
        assert client.get("/api/status").json()["llm"]["mode"] == "vision"
        sse_post(client, f"/api/chats/{chat['id']}/messages", {"content": "Und die Summe?"})
        assert llm.calls[-1]["images"] == [path]  # the image stays in view
        assert llm.log.count("llm.load.vision") == 1


def test_text_chat_after_text_load_switches_to_vision_once(vision_app):
    app = vision_app()
    llm = vision_app.llm
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        sse_post(client, f"/api/chats/{chat['id']}/messages", {"content": "Hallo"})
        assert llm.mode == "text" and "cache" in llm.calls[-1]
        img = upload_image(client, png_bytes()).json()
        sse_post(client, f"/api/chats/{chat['id']}/messages", {"content": "Was siehst du?", "images": [img["id"]]})
        # Memory rule: first unload text Qwen, then load via mlx-vlm
        assert llm.log[-3:] == ["llm.unload", "llm.load.vision", "llm.generate"]


def test_old_images_beyond_the_limit_become_notes(vision_app):
    app = vision_app()
    llm = vision_app.llm
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        for i in range(MAX_IMAGES_IN_CONTEXT + 1):
            img = upload_image(client, png_bytes(), name=f"b{i}.png").json()
            sse_post(client, f"/api/chats/{chat['id']}/messages", {"content": f"Bild {i}", "images": [img["id"]]})
        assert len(llm.calls[-1]["images"]) == MAX_IMAGES_IN_CONTEXT
        first = next(m for m in llm.messages[-1] if m["role"] == "user")
        assert "images" not in first and first["content"].startswith("[Bild angehängt: „b0.png“, nicht mehr im Blick]")


def test_images_need_vision(client):
    assert upload_image(client, png_bytes()).status_code == 409
    chat = client.post("/api/chats").json()
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "x", "images": ["cb-0000000000000000"]})
    assert r.status_code == 409


def test_missing_image_id_is_refused(vision_app):
    app = vision_app()
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "x", "images": ["cb-0000000000000000"]})
        assert r.status_code == 409 and "noch einmal" in r.json()["detail"]
        too_many = [f"cb-{i:016x}" for i in range(5)]
        assert client.post(f"/api/chats/{chat['id']}/messages", json={"content": "x", "images": too_many}).status_code == 422


def test_summary_of_an_image_chat_uses_notes(vision_app):
    app = vision_app()
    llm = vision_app.llm
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        img = upload_image(client, png_bytes(), name="quittung.png").json()
        sse_post(client, f"/api/chats/{chat['id']}/messages", {"content": "Lies das", "images": [img["id"]]})
        sse_post(client, f"/api/chats/{chat['id']}/summarize", {})
        first = next(m for m in llm.messages[-1] if m["role"] == "user")
        assert first["content"].startswith("[Bild angehängt: „quittung.png“]") and "images" not in first


def test_gallery_image_into_chat(vision_app):
    app = vision_app()
    studio = app.state.studio
    meta = studio.images.save(png_bytes((1216, 896)), {"prompt": "Leuchtturm", "preset": "entwurf"}, "B-0001")
    with open_client(app) as client:
        r = client.post("/api/chatbilder/aus-galerie", json={"image_id": meta["id"]})
        assert r.status_code == 201, r.text
        assert r.json()["name"] == "B-0001.png" and (r.json()["width"], r.json()["height"]) == (1024, 755)
        assert client.post("/api/chatbilder/aus-galerie", json={"image_id": "gibt-es-nicht"}).status_code == 404


def test_unsent_chat_images_are_pruned_after_a_day(tmp_path):
    store = ChatImageStore(tmp_path / "chatbilder")
    a = store.save(png_bytes(), "a.png")
    b = store.save(png_bytes(), "b.png")
    store.take([b["id"]])
    later = time.time() + 25 * 3600
    assert store.prune(now=later) == 1
    assert store.path(a["id"]) is None and store.path(b["id"]) is not None


# ---- Image mode: building blocks ------------------------------------------------------------------------
def test_vision_messages_and_flat_images():
    msgs = [
        {"role": "system", "content": "S"},
        {"role": "user", "content": "Was ist das?", "images": ["/a.jpg", "/b.jpg"]},
        {"role": "assistant", "content": "Ein Fuchs."},
        {"role": "user", "content": "Und hier?", "images": ["/c.jpg"]},
    ]
    out, total = vision_messages(msgs)
    assert total == 3
    assert out[1]["content"] == [{"type": "image"}, {"type": "image"}, {"type": "text", "text": "Was ist das?"}]
    assert out[2] == {"role": "assistant", "content": "Ein Fuchs."}
    assert flat_images(msgs) == ["/a.jpg", "/b.jpg", "/c.jpg"]


def test_vision_capable_reads_config_only(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    assert vision_capable(d) is False
    (d / "config.json").write_text(json.dumps({"model_type": "qwen3_5_moe"}))
    assert vision_capable(d) is False
    (d / "config.json").write_text(json.dumps({"model_type": "qwen3_5_moe", "vision_config": {"depth": 27}}))
    # True only with mlx-vlm installed: always on the Mac, never on Linux/Windows (pyproject markers)
    import importlib.util

    assert vision_capable(d) is (importlib.util.find_spec("mlx_vlm") is not None)


def test_real_qwen_folder_has_vision(settings):
    """Only reads config.json in the real model folder (if present), no loading."""
    real = Path(os.path.expanduser("~/Projekte/studio/modelle/Qwen3.6-35B-A3B-4bit"))
    if not real.is_dir():
        pytest.skip("Echter Modellordner fehlt")
    assert vision_capable(real) is True


FAKE_WHISPER_WORKER = r'''
import base64, json, sys
sys.path.insert(0, {src!r})
from studio_server.helper_worker import LineReader
reader = LineReader(sys.stdin.fileno())
def send(d):
    sys.stdout.write(json.dumps(d) + "\n"); sys.stdout.flush()
while True:
    req = reader.next(None)
    if req is None:
        if reader.eof: break
        continue
    if req.get("cmd") == "quit": break
    if req.get("cmd") == "load": send({{"ok": True}}); continue
    if req.get("cmd") == "transcribe":
        n = len(base64.b64decode(req["pcm"]))
        send({{"text": f"{{n}} Bytes auf {{req.get('language')}}", "seconds": 0.1}})
'''


@helper_pipes
def test_subprocess_whisper_sends_pcm_over_the_pipe(tmp_path):
    from studio_server.dictation import SubprocessWhisper

    src = str(Path(__file__).resolve().parents[1] / "src")
    script = tmp_path / "whisper.py"
    script.write_text(FAKE_WHISPER_WORKER.format(src=src))
    (tmp_path / "whisper").mkdir()
    w = SubprocessWhisper(tmp_path / "whisper", argv=[sys.executable, "-I", str(script)])
    try:
        pcm, _ = read_wav(wav_bytes(1.0))
        assert w.transcribe(pcm, "de") == {"text": f"{len(pcm)} Bytes auf de", "seconds": 0.1}
        assert w.loaded
    finally:
        w.unload()
    missing = SubprocessWhisper(tmp_path / "fehlt")
    with pytest.raises(HelperError, match="Diktat-Modell fehlt"):
        missing.load()


def test_workers_refuse_wrong_arguments(capsys):
    from studio_server import dictation_worker, helper_worker

    assert dictation_worker.main([]) == 2
    assert helper_worker.main([]) == 2


def test_min_score_between_measured_miss_and_hit():
    # Smoke test 12-16 with Qwen3-Embedding: unrelated question 0.362, matching passage 0.572
    from studio_server.knowledge import MIN_SCORE

    assert 0.362 < MIN_SCORE < 0.572
