# ruff: noqa: F811 - fixtures from other test files are imported and used as arguments
"""Reading a chat ahead of the next question, while the person still types it.

First when it runs and who ends it, with a fake model, then `MlxBackend` with the tiny random model of
test_prompt_marks.py (only on a Mac with Apple silicon): the answer must be the same with and without it."""

import asyncio
import threading
import time

import pytest
from studio_server import chat_context
from studio_server import llm as llm_module
from studio_server.llm import CacheUse, sampling_for
from studio_server.workbench import Holder

from conftest import KeepAwake, quiet_betrieb
from test_llm_idle import drain, until
from test_preload import Qwen, Setup
from test_prompt_marks import (  # noqa: F401
    SYSTEM, StopAfter, TinyBackend, ask, backend, held, length, same, send, stream, tiny, user, wait_for,
)


class Reader(Qwen):
    """Reads until `read_gate` opens or somebody stops it."""

    def __init__(self, log=None):
        super().__init__(log)
        self.read_gate = threading.Event()
        self.reads = []  # (chat, first question?, messages)

    def read_ahead(self, messages, tools, cache, stop, limit, first):
        self.reads.append((cache.chat_id, first, messages))
        self.log.append("read")
        while not stop.is_set() and not self.read_gate.is_set():
            time.sleep(0.002)
        self.log.append("read stopped" if stop.is_set() else "read done")

    def forget(self, chat_id):
        self.log.append(f"forget {chat_id}")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr("test_preload.Qwen", Reader)
    return lambda **kw: Setup(tmp_path, **kw)


TURN = ({"role": "user", "content": "Eins"}, {"role": "assistant", "content": "Zwei"})


async def reading(s, chat) -> None:
    """Preload `chat` and wait until it is read."""
    n = len(s.qwen.reads)
    assert await s.preload(chat) in ("started", "ready")
    await until(lambda: len(s.qwen.reads) > n)


# ---- What is read -----------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_reads_the_history_and_uses_the_key_of_the_next_question(setup):
    s = setup()
    s.qwen.read_gate.set()
    chat = s.chat(*TURN)
    seen = []
    read_ahead = s.qwen.read_ahead
    s.qwen.read_ahead = lambda messages, tools, cache, *a: (seen.append(cache), read_ahead(messages, tools, cache, *a))
    await reading(s, chat)
    await s.assistant.preload_ended()
    assert [m["content"] for m in s.qwen.reads[0][2]] == ["Eins", "Zwei", "?"] and s.qwen.reads[0][:2] == (chat, False)
    assert len(s.chats.get(chat)["messages"]) == 2 and s.bench.state == "frei"
    await drain(s.assistant.start_chat(chat, "Drei", True))
    assert s.qwen.calls[-1]["cache"].key == seen[0].key
    # a new chat has only its system message, also with an id already
    await reading(s, None)
    await s.assistant.preload_ended()
    empty = s.chat()
    await reading(s, empty)
    await s.assistant.preload_ended()
    assert [r[:2] for r in s.qwen.reads[1:]] == [("", True), (empty, True)]
    await s.end()


@pytest.mark.anyio
async def test_a_loaded_model_reads_under_the_same_gate(setup):
    reason = []

    async def gate(*_):
        return reason[0] if reason else None

    s = setup(gate=gate)
    s.qwen.read_gate.set()
    await s.llm.ensure_loaded()
    s.log.clear()
    reason.append("battery")
    assert await s.preload(s.chat(*TURN)) == "skipped"
    assert s.log == []
    reason.clear()
    await reading(s, s.chat(*TURN))
    assert "llm.load" not in s.log
    await s.end()


@pytest.mark.anyio
async def test_not_read(setup):
    s = setup()
    s.qwen.read_gate.set()

    async def nothing(chat, **kw):
        await s.preload(chat, **kw)
        await until(lambda: s.assistant._preload is None)
        assert s.qwen.reads == [] and s.bench.state == "frei"

    await nothing(s.chat({"role": "user", "content": "?", "images": [{"id": "x"}]}))
    await nothing(s.chat(*TURN), images=True)
    await s.llm.unload()
    full = {**TURN[1], "stats": {"context_tokens": int(0.75 * s.llm.context_limit)}}
    await nothing(s.chat(TURN[0], full))  # a summary is due
    await nothing(s.chat({"role": "user", "content": "x" * 400_000}))  # estimated
    await s.end()


@pytest.mark.anyio
async def test_the_unused_preload_goes_while_it_reads(setup, monkeypatch):
    monkeypatch.setattr(llm_module, "PRELOAD_SECONDS", 0.15)
    s = setup()
    started = time.monotonic()
    await reading(s, s.chat(*TURN))
    at = s.llm.status()["unload_at"]
    assert at and s.llm.state == "ready" and not s.llm.busy
    await until(lambda: s.llm.state == "unloaded")
    assert time.monotonic() - started < 2
    assert s.log == ["llm.load", "read", "read stopped", "unloading", "llm.unload"]
    await s.end()


# ---- Who ends it ------------------------------------------------------------------------------------
@pytest.mark.anyio
@pytest.mark.parametrize("same_chat", [True, False])
async def test_a_question_never_waits_for_the_rest(setup, same_chat):
    s = setup()
    chat = s.chat(*TURN)
    await reading(s, chat)
    events = await drain(s.assistant.start_chat(chat if same_chat else s.chat(), "Drei", False))
    assert events[-1][0] == "done" and all(kind != "waiting" for kind, _ in events)
    assert s.log == ["llm.load", "read", "read stopped", "llm.generate"]
    assert s.bench.state == "frei" and s.assistant._preload is None
    await s.end()


@pytest.mark.anyio
async def test_an_image_job_ends_it_and_renders_alone(setup):
    s = setup()
    await reading(s, s.chat(*TURN))
    await s.image_job()
    assert s.log == ["llm.load", "read", "read stopped", "unloading", "llm.unload", "render", "rendered"]
    assert s.bench.state == "frei"
    await s.end()


@pytest.mark.anyio
async def test_the_workbench_of_the_next_holder_stays_taken(setup):
    s = setup()
    await reading(s, s.chat(*TURN))
    other = Holder("bild")
    await s.bench.acquire(other)
    await s.assistant.preload_ended()
    assert s.bench.holder is other
    s.bench.release()
    await s.end()


@pytest.mark.anyio
@pytest.mark.parametrize("end", ["unload_now", "unload"])
async def test_unloading_ends_it(setup, end):
    s = setup()
    await reading(s, s.chat(*TURN))
    assert await getattr(s.llm, end)() is True
    assert s.log[-3:] == ["read stopped", "unloading", "llm.unload"] and s.llm.state == "unloaded"
    await s.end()


@pytest.mark.anyio
async def test_work_that_refuses_when_the_workbench_is_taken_ends_it(setup):
    """Update, model change, workspace: they call `preload_ended` first."""
    s = setup()
    await reading(s, s.chat(*TURN))
    await s.assistant.preload_ended()
    assert s.log[-1] == "read stopped" and s.bench.holder is None and not s.llm.busy
    await s.end()


@pytest.mark.anyio
async def test_a_preload_that_waited_too_does_not_come_first(setup):
    """Typing in a second chat ends the reading of the first one, and at that moment a workspace job starts."""
    s = setup()
    first, second = s.chat(*TURN), s.chat(*TURN)
    await reading(s, first)

    async def workspace():
        await s.assistant.preload_ended()
        return s.bench.try_acquire(Holder("bild"))

    typed, job = asyncio.create_task(s.preload(second)), asyncio.create_task(workspace())
    assert await typed == "ready" and await job is True
    assert [r[0] for r in s.qwen.reads] == [first]
    s.bench.release()
    await s.end()


@pytest.mark.anyio
async def test_a_preload_cancelled_before_it_began_holds_nobody_up(setup):
    s = setup()
    await s.preload(s.chat(*TURN))
    await s.assistant.shutdown()
    await asyncio.wait_for(s.assistant.preload_ended(), 2)
    assert s.log == []
    s.llm.shutdown()


@pytest.mark.anyio
async def test_nothing_is_read_if_somebody_came_during_the_load(setup):
    s = setup()
    s.qwen.load_gate.clear()
    chat = s.chat(*TURN)
    await s.preload(chat)
    await until(lambda: s.log == ["llm.load"])
    ended = asyncio.create_task(s.assistant.preload_ended())
    await asyncio.sleep(0.01)
    s.qwen.load_gate.set()
    await ended
    assert s.log == ["llm.load"]
    await s.end()


@pytest.mark.anyio
async def test_shutdown_ends_it(setup):
    s = setup()
    await reading(s, s.chat(*TURN))
    await s.end()
    await until(lambda: s.log[-1] == "read stopped")
    assert not s.assistant._tasks


# ---- Another chat, a deleted one --------------------------------------------------------------------
@pytest.mark.anyio
async def test_another_chat_is_read_instead(setup):
    s = setup()
    first, second = s.chat(*TURN), s.chat(*TURN)
    s.qwen.load_gate.clear()
    await s.preload(None)
    await until(lambda: s.log == ["llm.load"])
    assert await s.preload(first) == "started"  # while loading: the latest wish counts
    s.qwen.load_gate.set()
    await until(lambda: s.qwen.reads)
    assert await s.preload(first) == "ready" and len(s.qwen.reads) == 1  # more typing changes nothing
    await reading(s, second)
    assert [r[0] for r in s.qwen.reads] == [first, second]
    assert s.log == ["llm.load", "read", "read stopped", "read"]
    await s.end()


@pytest.mark.anyio
async def test_a_picture_attached_while_reading(setup):
    s = setup()
    chat = s.chat(*TURN)
    await reading(s, chat)
    assert await s.preload(chat, images=True) == "started"
    await until(lambda: s.llm.mode == "vision")
    assert s.log == ["llm.load", "read", "read stopped", "unloading", "llm.unload", "llm.load.vision"]
    await s.end()


@pytest.mark.anyio
async def test_deleting_a_chat_ends_its_reading_only(setup):
    s = setup()
    chat = s.chat(*TURN)
    await reading(s, chat)
    s.llm.forget("other")
    await asyncio.sleep(0.02)
    assert s.log[-1] == "read"
    s.chats.delete(chat)
    s.llm.forget(chat)
    await until(lambda: s.log[-1] == f"forget {chat}")
    assert s.log[-3:] == ["read stopped", "forget other", f"forget {chat}"]
    await s.end()


@pytest.mark.anyio
async def test_a_chat_deleted_during_the_load_is_not_read(setup):
    s = setup()
    s.qwen.load_gate.clear()
    chat = s.chat(*TURN)
    await s.preload(chat)
    await until(lambda: s.log == ["llm.load"])
    s.chats.delete(chat)
    s.qwen.load_gate.set()
    await until(lambda: s.assistant._preload is None)
    assert s.qwen.reads == []
    await s.end()


@pytest.mark.anyio
async def test_an_error_is_only_noted(setup, caplog):
    s = setup()

    def broken(*_):
        raise RuntimeError("ValueError")

    s.qwen.read_ahead = broken
    chat = s.chat(*TURN)
    await s.preload(chat)
    await until(lambda: s.assistant._preload is None)
    assert "ahead of the question failed: ValueError" in caplog.text and "Eins" not in caplog.text
    assert (await drain(s.assistant.start_chat(chat, "Drei", False)))[-1][0] == "done"
    await s.end()


# ---- MlxBackend with a tiny random model ------------------------------------------------------------
LONG = "Lies das. " * 500  # with SYSTEM four parts of 2048 tokens
HISTORY = [user(LONG), {"role": "assistant", "content": "Gelesen."}]


def ahead(b, messages, key="k1", *, chat="c1", first=False, system=SYSTEM, stop=None, limit=10**6):
    chat_messages = [{"role": "system", "content": system}, *messages, user("?")]
    b.read_ahead(chat_messages, None, CacheUse(chat, key, "?"), stop or threading.Event(), limit, first)


@pytest.fixture
def cold(tiny, tmp_path):
    b = TinyBackend(tmp_path / "cold", tiny)
    b.load()
    return b


@pytest.mark.parametrize("thinking", [False, True])
def test_the_answer_is_the_same_and_only_the_question_is_read(backend, cold, thinking):
    question = [*HISTORY, user("Und nun?")]
    plain = ask(cold, question, "k1", thinking=thinking)
    ahead(backend, HISTORY)
    assert backend.session.key == "k1" and not backend.session.rest
    after = ask(backend, question, "k1", thinking=thinking)
    assert after[0] == plain[0] and same(after[2], plain[2])
    assert after[1] == length("Und nun?", thinking) < plain[1]
    assert backend.session.mark.key == "k1" and ask(backend, question, "k1", thinking=thinking)[0] == plain[0]


@pytest.mark.parametrize("looks", [0, 1, 2, 3, 4, 5])
def test_an_interrupted_reading_goes_on_with_the_question(backend, cold, looks):
    question = [*HISTORY, user("Und nun?")]
    plain = ask(cold, question, "k1")
    ahead(backend, HISTORY, stop=StopAfter(looks + 1))  # the first look is before the first part
    session = backend.session
    whole = session.tokens + session.rest
    assert len(session.tokens) in (0, 2048, 4096, 6144, len(whole) - 1, len(whole))
    assert session.cache[-1].offset == len(session.tokens)
    rest = len(session.rest)
    after = ask(backend, question, "k1")
    assert after[0] == plain[0] and same(after[2], plain[2]) and after[1] == rest + length("Und nun?")


def test_an_interrupted_reading_goes_on_with_the_next_preload(backend, cold):
    ahead(backend, HISTORY, stop=StopAfter(2))
    session = backend.session
    assert session.rest
    ahead(backend, HISTORY)
    assert backend.session is session and not session.rest
    question = [*HISTORY, user("Und nun?")]
    assert same(ask(backend, question, "k1")[2], ask(cold, question, "k1")[2])


def test_an_interrupted_reading_is_no_answer_for_another_question(backend, cold):
    for key, chat in (("k2", "c1"), ("k1", "c2")):  # persona changed; another chat
        ahead(backend, HISTORY, chat=chat, stop=StopAfter(2))
        other = ask(backend, [user("Eins")], key)
        assert other[0] == ask(cold, [user("Eins")], key)[0] and other[1] > 2048 and backend.session.chat_id == "c1"
        assert not backend.session.rest


def test_a_stop_while_the_rest_is_read(backend):
    ahead(backend, HISTORY, stop=StopAfter(2))
    assert ask(backend, [*HISTORY, user("Und?")], "k1", stop=StopAfter(1)) == ("", 0, None)


def test_a_new_chat_uses_only_the_same_system_message(backend, cold):
    plain = ask(cold, [user("Eins")], "k0")
    ahead(backend, [], "k0", chat="", first=True)
    assert backend.session.key is None and backend.session.mark is None
    after = ask(backend, [user("Eins")], "k0")  # the chat has got its id by now
    assert after[0] == plain[0] and same(after[2], plain[2]) and after[1] == length("Eins")
    assert backend.session.chat_id == "c1"
    # one character differs, as the clock time does: everything is read, although the key is the same
    backend.drop_cache()
    ahead(backend, [], "k0", chat="c1", first=True, system=SYSTEM + "12:01")
    after = ask(backend, [user("Eins")], "k0")
    assert after[1] == plain[1] and same(after[2], plain[2])


def test_a_new_chat_never_costs_the_cache_of_another_one(backend):
    def new_chat(system=SYSTEM):
        ahead(backend, [], "k0", chat="", first=True, system=system)

    new_chat(SYSTEM + "12:00")
    old = backend.session
    new_chat(SYSTEM + "12:01")  # only a system message, and it is out of date
    assert backend.session is not old and not backend.session.rest
    ask(backend, [user("Eins")], "k0")  # stopped: only the mark is left
    stopped = backend.session
    assert stopped.key is None and stopped.mark is not None
    new_chat()
    assert backend.session is stopped
    backend.commit_cache("c1", "k1")
    new_chat()
    assert backend.session is stopped
    ahead(backend, HISTORY, "k2", stop=StopAfter(2))  # read in part
    part = backend.session
    new_chat()
    assert backend.session is part and part.rest


def test_nothing_is_read_twice_or_for_nothing(backend, monkeypatch):
    first = ask(backend, [user("Eins")], "k0", commit="k1")
    session, state = backend.session, held(backend)
    history = [user("Eins"), {"role": "assistant", "content": first[0]}]
    ahead(backend, history, "k1")  # the answer was just written
    ahead(backend, [], "k0")  # the mark before the last question fits
    ahead(backend, history, "k2", limit=2048)  # too long
    ahead(backend, history, "k2", stop=StopAfter(0))
    monkeypatch.setattr(backend, "mode", "vision")
    ahead(backend, history, "k2")
    assert backend.session is session and same(held(backend), state)
    monkeypatch.setattr(backend, "mode", "text")
    monkeypatch.setattr(backend, "model_dir", backend.model_dir.with_name("hf-tiny"))
    ahead(backend, history, "k2")
    assert backend.session is session


def test_forgetting_covers_a_half_read_chat(backend):
    ahead(backend, HISTORY, stop=StopAfter(2))
    backend.forget("c1")
    assert backend.session is None


def test_an_error_keeps_nothing_and_does_not_quote_the_chat(backend, monkeypatch):
    def broken(*_a, **_kw):
        raise ValueError("Lies das.")

    ahead(backend, HISTORY, stop=StopAfter(2))
    monkeypatch.setattr(backend, "render_prompt", broken)
    with pytest.raises(RuntimeError, match="^ValueError$"):
        ahead(backend, HISTORY)
    assert backend.session is None


# ---- The whole way through the app ------------------------------------------------------------------
class Seeded(TinyBackend):
    def stream(self, prompt, max_tokens, **opts):
        import mlx.core as mx

        mx.random.seed(7)
        opts["sampling"] = sampling_for("normal", False)
        yield from super().stream(prompt, max_tokens, **opts)


@pytest.fixture
def studio(tiny, settings, fake_engine, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from studio_server.app import create_app

    settings.model_dir.mkdir(parents=True)
    clock = {"time": "12:00", "uhrzeit": "12:00"}
    real = chat_context.date_values
    monkeypatch.setattr(chat_context, "date_values", lambda *a, **kw: {**real(*a, **kw), **clock})
    b = Seeded(tmp_path / "tiny", tiny)
    app = create_app(settings, llm_backend=b, engine=fake_engine.make(settings.arbeit_dir), start_workers=False,
                     betrieb=quiet_betrieb(settings.home), keep_awake=KeepAwake(enabled=False), helper_backend=None)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as client:
        yield client, b, app.state.studio, clock


def preload(client, studio, chat):
    r = client.post("/api/llm/preload", json={"chat_id": chat}).json()
    assert r["state"] in ("started", "ready"), r
    wait_for(lambda: studio.assistant._preload is None)


def unload(client):
    assert client.post("/api/llm/unload").status_code == 200


def test_app_open_chat(studio):
    client, b, app, clock = studio
    answers, states = [], []
    for with_preload in (False, True):
        clock.update(time="12:00", uhrzeit="12:00")
        chat = client.post("/api/chats").json()["id"]
        send(client, chat, "Eins")
        unload(client)
        if with_preload:
            preload(client, app, chat)
            clock.update(time="12:07", uhrzeit="12:07")  # as in a running chat: the time of the reading stays
        answers.append(send(client, chat, "Zwei")[-1][1]["message"]["content"])
        states.append(list(b.session.tokens))
        assert (b.read[-1] == length("Zwei")) is with_preload
    assert answers[0] == answers[1] and states[0] == states[1]
    session = b.session
    preload(client, app, chat)  # after an answer: nothing to read
    assert b.session is session
    send(client, chat, "Drei")
    assert b.read[-1] < 100


def test_app_new_chat(studio):
    client, b, app, clock = studio
    preload(client, app, None)
    chat = client.post("/api/chats").json()["id"]
    send(client, chat, "Eins")
    assert b.read[-1] == length("Eins")
    # a minute later the system message has another time
    unload(client)
    preload(client, app, None)
    clock.update(time="12:01", uhrzeit="12:01")
    chat = client.post("/api/chats").json()["id"]
    send(client, chat, "Eins")
    assert b.read[-1] > 500
    text = b.tokenizer.decode(b.session.tokens)
    assert "12:01" in text and "12:00" not in text


def test_app_typing_in_a_new_chat_keeps_the_open_one(studio):
    client, b, app, _ = studio
    chat = client.post("/api/chats").json()["id"]
    send(client, chat, LONG)
    preload(client, app, None)
    send(client, chat, "Kurz?")
    assert b.read[-1] < 100
    preload(client, app, client.post("/api/chats").json()["id"])
    stream(client, f"/api/chats/{chat}/regenerate")
    assert b.read[-1] < 100


def test_app_persona_change_and_delete(studio):
    client, b, app, _ = studio
    chat = client.post("/api/chats").json()["id"]
    send(client, chat, "Eins")
    unload(client)
    preload(client, app, chat)
    assert client.patch(f"/api/chats/{chat}", json={"persona_id": "code"}).status_code == 200
    send(client, chat, "Zwei")
    assert b.read[-1] > 500 and app.context.personas.get("code")["prompt"] in b.tokenizer.decode(b.session.tokens)
    unload(client)
    preload(client, app, chat)
    assert b.session.chat_id == chat
    assert client.delete(f"/api/chats/{chat}").status_code == 204
    wait_for(lambda: b.session is None)
