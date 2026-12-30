"""Prompt cache with one mark before the last question: Regenerate, a changed question, Stop while
reading, and forgetting a deleted chat.

First the fingerprints with the fake chat model (every platform), then `MlxBackend` with a tiny random
model of the same architecture as Qwen3.6 (only on a Mac with Apple silicon; no weights are loaded)."""

from __future__ import annotations

import json
import threading
import time

import pytest
from conftest import read_sse
from studio_server import chat_context
from studio_server.llm import (
    IM_END,
    PRESENCE_CONTEXT,
    CacheUse,
    LLMService,
    MlxBackend,
    _penalty_with_context,
    append_suffix,
    sampling_for,
)


def stream(client, path, body=None):
    with client.stream("POST", path, json=body or {}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def send(client, chat_id, content):
    return stream(client, f"/api/chats/{chat_id}/messages", {"content": content})


def wait_for(cond, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached")


# ---- Fingerprints ---------------------------------------------------------------------------
def test_regenerate_and_edit_use_the_fingerprint_of_the_last_question(client, fake_llm):
    chat = client.post("/api/chats").json()["id"]
    for question in ("Eins", "Zwei"):
        send(client, chat, question)
        asked = fake_llm.calls[-1]["cache"]
        assert asked.key
        stream(client, f"/api/chats/{chat}/regenerate")
        again = fake_llm.calls[-1]["cache"]
        assert (again.key, again.append_user) == (asked.key, question)
        last = [m for m in client.get(f"/api/chats/{chat}").json()["messages"] if m["role"] == "user"][-1]
        stream(client, f"/api/chats/{chat}/messages/{last['id']}/edit", {"content": question + ", genauer"})
        edited = fake_llm.calls[-1]["cache"]
        assert (edited.key, edited.append_user) == (asked.key, question + ", genauer")


@pytest.mark.parametrize("change", ["persona", "note", "date"])
def test_a_changed_system_message_misses(client, fake_llm, monkeypatch, change):
    chat = client.post("/api/chats").json()["id"]
    send(client, chat, "Eins")
    before = fake_llm.calls[-1]["cache"].key
    if change == "persona":
        assert client.patch(f"/api/chats/{chat}", json={"persona_id": "code"}).status_code == 200
    elif change == "note":
        assert client.post("/api/notizen", json={"text": "Ich heiße Kim."}).status_code < 300
    else:
        real = chat_context.date_values
        monkeypatch.setattr(chat_context, "date_values", lambda *a, **kw: {**real(*a, **kw), "datum": "1. Januar 2031"})
    stream(client, f"/api/chats/{chat}/regenerate")
    assert fake_llm.calls[-1]["cache"].key != before


def test_after_stop_regenerate_matches_and_a_new_question_does_not(client, fake_llm):
    chat = client.post("/api/chats").json()["id"]
    send(client, chat, "Eins")
    fake_llm.script, fake_llm.token_delay = [f"w{i} " for i in range(300)], 0.01
    start = fake_llm.yielded
    t = threading.Thread(target=lambda: send(client, chat, "Erzähl lange"))
    t.start()
    wait_for(lambda: fake_llm.yielded >= start + 5)
    client.post(f"/api/chats/{chat}/stop")
    t.join(5)
    stopped = fake_llm.calls[-1]["cache"].key
    fake_llm.script, fake_llm.token_delay = ["Ok"], 0.0
    commits = [key for _, key in fake_llm.commits]

    send(client, chat, "Neue Frage")
    assert fake_llm.calls[-1]["cache"].key not in (stopped, *commits)
    last = [m for m in client.get(f"/api/chats/{chat}").json()["messages"] if m["role"] == "user"][-2]
    stream(client, f"/api/chats/{chat}/messages/{last['id']}/edit", {"content": "Erzähl kurz"})
    assert fake_llm.calls[-1]["cache"].key == stopped


def test_after_a_summary_the_next_question_has_its_fingerprint(client, fake_llm):
    chat = client.post("/api/chats").json()["id"]
    send(client, chat, "Eins")
    stream(client, f"/api/chats/{chat}/summarize")
    summary = fake_llm.calls[-1]["cache"].key
    send(client, chat, "Zwei")
    assert fake_llm.calls[-1]["cache"].key == summary == fake_llm.commits[0][1]


def test_deleting_a_chat_forgets_it_without_waiting(client, fake_llm):
    forgotten = []
    fake_llm.forget = forgotten.append
    temporary = client.post("/api/chats", json={"temporary": True}).json()["id"]
    saved = client.post("/api/chats").json()["id"]
    fake_llm.load_gate = threading.Event()
    t = threading.Thread(target=lambda: send(client, saved, "Hallo"))
    t.start()
    try:
        wait_for(lambda: "llm.load" in fake_llm.log)
        # the model is still loading: the request does not wait for it
        assert client.delete(f"/api/chats/{temporary}").status_code == 204
        assert client.delete(f"/api/chats/{saved}").status_code == 204
        assert forgotten == []
    finally:
        fake_llm.load_gate.set()
        t.join(5)
    wait_for(lambda: forgotten == [temporary, saved])
    assert client.delete("/api/chats/nope").status_code == 404 and len(forgotten) == 2


def test_backends_without_forget_and_errors_are_harmless(fake_llm):
    service = LLMService(fake_llm)
    service.forget("c1")
    fake_llm.forget = lambda chat_id: 1 / 0
    service.forget("c1")
    service.shutdown()
    service.forget("c1")  # after the end: nothing, no error


def test_the_question_is_trimmed_as_in_the_chat_template():
    assert append_suffix("\n Und? \n", False, closed=True) == append_suffix("Und?", False, closed=True)


# ---- MlxBackend with a tiny random model ------------------------------------------------------
SPECIAL = {"<|im_start|>": 990, IM_END: 991, "</think>": 992, "<tool_call>": 993}
SYSTEM = "Du hilfst. " * 210  # with the head of the question more than one part of 2048 tokens


class Letters:
    """One character is one token, except the special ones."""

    def encode(self, text, add_special_tokens=False):
        out = []
        while text:
            name = next((s for s in SPECIAL if text.startswith(s)), None)
            out.append(SPECIAL[name] if name else ord(text[0]) % 990)
            text = text[len(name) if name else 1:]
        return out

    def decode(self, ids):
        names = {v: k for k, v in SPECIAL.items()}
        return "".join(names.get(int(i)) or chr(int(i)) for i in ids)

    def apply_chat_template(self, messages, add_generation_prompt=True, tokenize=False, enable_thinking=False, tools=None):
        text = "".join(f"<|im_start|>{m['role']}\n{m['content'].strip()}{IM_END}\n" for m in messages)
        return text + "<|im_start|>assistant\n" + ("<think>\n" if enable_thinking else "<think>\n\n</think>\n\n")


@pytest.fixture(scope="module")
def tiny():
    """(model, tokenizer): the layers of Qwen3.6 (ArraysCache and KVCache), random and very small."""
    mx = pytest.importorskip("mlx.core", reason="MLX exists only on macOS arm64")
    pytest.importorskip("mlx_lm", reason="mlx-lm exists only on macOS arm64")
    if not mx.metal.is_available():
        pytest.skip("no Metal device")
    from mlx_lm.models import qwen3_5_moe
    from mlx_lm.tokenizer_utils import NaiveStreamingDetokenizer, TokenizerWrapper

    mx.random.seed(1)
    text = {
        "model_type": "qwen3_5_moe_text", "hidden_size": 64, "num_hidden_layers": 4, "num_attention_heads": 4,
        "num_key_value_heads": 2, "head_dim": 32, "vocab_size": 1000, "linear_num_value_heads": 4,
        "linear_num_key_heads": 2, "linear_key_head_dim": 32, "linear_value_head_dim": 16, "linear_conv_kernel_dim": 4,
        "full_attention_interval": 4, "num_experts": 4, "num_experts_per_tok": 2, "moe_intermediate_size": 32,
        "shared_expert_intermediate_size": 32, "intermediate_size": 64, "rms_norm_eps": 1e-6,
        "max_position_embeddings": 16384,
        "rope_parameters": {"type": "default", "mrope_section": [6, 5, 5], "rope_theta": 1e7, "partial_rotary_factor": 0.25},
    }
    model = qwen3_5_moe.Model(qwen3_5_moe.ModelArgs.from_dict({"model_type": "qwen3_5_moe", "text_config": text}))
    model.set_dtype(mx.bfloat16)
    model.eval()  # as `mlx_lm.load` does: with the Metal kernel, not the slow path for training
    mx.eval(model.parameters())

    class Tokenizer(TokenizerWrapper):
        def __init__(self):
            self._tokenizer = Letters()
            self._detokenizer = NaiveStreamingDetokenizer(self._tokenizer)
            self._eos_token_ids = {SPECIAL[IM_END]}

        def apply_chat_template(self, *args, **kwargs):
            return self._tokenizer.apply_chat_template(*args, **kwargs)

    return model, Tokenizer()


class StopAfter:
    """Stop flag that the person sets at the n-th look."""

    def __init__(self, looks, real=None):
        self.looks, self.real = looks, real

    def is_set(self):
        self.looks -= 1
        if self.looks < 0 and self.real is not None:
            self.real.set()
        return self.looks < 0


class TinyBackend(MlxBackend):
    """`load` takes the tiny model; answers have at most 12 tokens."""

    def __init__(self, folder, tiny):
        super().__init__(folder)
        self.tiny, self.stop_after, self.read = tiny, None, []

    def load(self, vision=False):
        self.model, self.tokenizer = self.tiny
        self.mode = "text"

    def stream(self, prompt, max_tokens, **opts):
        if self.stop_after is not None:
            opts["stop"], self.stop_after = StopAfter(self.stop_after, opts.get("stop")), None
        read = 0
        for chunk in super().stream(prompt, min(max_tokens, 12), **opts):
            read = chunk.prompt_tokens
            yield chunk
        if "cache" in opts:
            self.read.append(read)


@pytest.fixture
def backend(tiny, tmp_path):
    b = TinyBackend(tmp_path / "tiny", tiny)
    b.load()
    return b


def ask(b, messages, key, *, commit=None, stop=None, thinking=False, seed=7):
    """One answer as the service asks for it: (text, tokens read, what the cache holds)."""
    import mlx.core as mx

    mx.random.seed(seed)
    chat = [{"role": "system", "content": SYSTEM}, *messages]
    cache = CacheUse("c1", key, messages[-1]["content"], thinking)
    chunks = list(b.stream(b.render_prompt(chat, thinking), 12, sampling=sampling_for("normal", thinking), cache=cache, stop=stop))
    if commit:
        assert b.commit_cache("c1", commit)
    return "".join(c.text for c in chunks), chunks[-1].prompt_tokens if chunks else 0, held(b)


def held(b):
    """Tokens and arrays of the cache, only the part that counts."""
    from mlx_lm.models.cache import KVCache

    if b.session is None:
        return None
    arrays = []
    for c in b.session.cache:
        arrays.extend(c.keys_and_values() if type(c) is KVCache else c.cache)
    return list(b.session.tokens), arrays


def same(a, b):
    import mlx.core as mx

    return a[0] == b[0] and len(a[1]) == len(b[1]) and all(mx.array_equal(x, y).item() for x, y in zip(a[1], b[1], strict=True))


def user(text):
    return {"role": "user", "content": text}


def length(text, thinking=False):
    return len(Letters().encode(append_suffix(text, thinking, closed=True)))


def test_regenerate_from_the_mark_equals_the_first_run(backend):
    text, read, state = ask(backend, [user("Wie spät ist es?")], "k0", commit="k1")
    assert len(text) and read == len(state[0]) - 12 > 2048  # everything read for this answer, not only the question
    for _ in range(2):
        again, reread, restate = ask(backend, [user("Wie spät ist es?")], "k0", commit="k1")
        assert again == text and reread == length("Wie spät ist es?") and same(restate, state)


def test_an_edited_question_from_the_mark_equals_a_cold_one(backend, tiny, tmp_path):
    ask(backend, [user("Wie spät ist es?")], "k0", commit="k1")
    warm = ask(backend, [user("  Und morgen? ")], "k0", thinking=True)
    other = TinyBackend(tmp_path / "other", tiny)
    other.load()
    cold = ask(other, [user("  Und morgen? ")], "k0", thinking=True)
    assert warm[0] == cold[0] and same(warm[2], cold[2])
    assert warm[1] == length("Und morgen?", True) < cold[1]


def test_the_mark_moves_with_the_next_question(backend):
    first, _, state = ask(backend, [user("Eins")], "k0", commit="k1")
    history = [user("Eins"), {"role": "assistant", "content": first}, user("Zwei")]
    second, read, after = ask(backend, history, "k1", commit="k2")
    assert read < 100 and after[0][:len(state[0])] == state[0]
    again, reread, restate = ask(backend, history, "k1", commit="k2")
    assert (again, reread) == (second, read) and same(restate, after)
    # the mark before the first question is gone: only one is kept
    assert ask(backend, [user("Eins")], "k0")[1] > 2048


@pytest.mark.parametrize("looks", [1, 2, 3])
def test_stop_while_reading_goes_back_to_the_mark(backend, looks):
    long = "Lies das. " * 600  # three parts
    ask(backend, [user("Eins")], "k0", commit="k1")
    history = [user("Eins"), {"role": "assistant", "content": "x"}, user(long)]
    before = held(backend)
    text, read, state = ask(backend, history, "k1", stop=StopAfter(looks))
    assert (text, read) == ("", 0) and same(state, before)
    interrupted = ask(backend, history, "k1")
    assert interrupted[1] < 6100
    whole = ask(backend, history, "k1")
    assert interrupted[0] == whole[0] and same(interrupted[2], whole[2])


def test_stop_while_reading_the_start_of_a_chat_leaves_nothing(backend):
    for looks in (0, 1, 2):
        assert ask(backend, [user("Eins")], "k0", stop=StopAfter(looks)) == ("", 0, None)
    # without a fingerprint there is no mark: a stop drops the cache as well
    assert ask(backend, [user("Eins")], None, stop=StopAfter(1)) == ("", 0, None)
    ask(backend, [user("Eins")], None)
    assert backend.session.mark is None and backend.session.key is None


def test_a_stopped_title_keeps_the_cache_of_the_chat(backend):
    _, _, state = ask(backend, [user("Eins")], "k0", commit="k1")
    assert list(backend.stream("Titel", 5, stop=StopAfter(0))) == []
    assert backend.session.key == "k1" and same(held(backend), state)


def test_an_error_while_reading_drops_the_cache(backend, monkeypatch):
    ask(backend, [user("Eins")], "k0", commit="k1")
    monkeypatch.setattr(StopAfter, "is_set", lambda self: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        ask(backend, [user("Zwei")], "k0", stop=StopAfter(0))
    assert backend.session is None


def test_an_answer_stopped_while_writing_can_be_written_again(backend):
    messages = [{"role": "system", "content": SYSTEM}, user("Eins")]
    gen = backend.stream(backend.render_prompt(messages, False), 12, cache=CacheUse("c1", "k0", "Eins"))
    next(gen)
    next(gen)
    gen.close()
    assert backend.session.key is None and len(backend.session.tokens) > backend.session.mark.position
    assert ask(backend, [user("Eins")], "k0")[1] == length("Eins")


def test_no_mark_when_the_earlier_state_is_not_certain(backend, tiny, tmp_path):
    from mlx_lm.models.cache import RotatingKVCache

    # the prompt does not end with the question as Studio would append it
    list(backend.stream("etwas anderes", 5, cache=CacheUse("c1", "k0", "Eins")))
    assert backend.session.mark is None
    ask(backend, [user("Eins")], "k0")
    assert backend.session.mark is not None
    backend.session.cache = [RotatingKVCache(max_size=8)]
    assert not backend._can_mark(backend.session)

    search = TinyBackend(tmp_path / "hf-tiny", tiny)
    search._template_process = lambda mode: Letters()  # it turns the prompt into tokens for a model from the search
    search.load()
    prompt = Letters().apply_chat_template([user("Eins")])
    list(search.stream(prompt, 5, cache=CacheUse("c1", "k0", "Eins")))
    assert search.session.mark is None


def test_another_chat_and_forgetting_leave_nothing(backend):
    ask(backend, [user("Eins")], "k0", commit="k1")
    backend.forget("c2")
    assert backend.session is not None
    backend.forget("c1")
    assert backend.session is None
    ask(backend, [user("Eins")], "k0")
    other = [{"role": "system", "content": "Kurz."}, user("Eins")]
    list(backend.stream(backend.render_prompt(other, False), 5, cache=CacheUse("c2", "k0", "Eins")))
    assert backend.session.chat_id == "c2" and backend.session.mark.position < 100
    backend.unload()
    assert backend.session is None


def test_the_local_api_reuses_the_same_start_beside_the_chat(backend, tiny, tmp_path):
    """prefix_cache.py with a real cache: what is held is what was sent, and the chat keeps its own.

    Answers are compared only where both runs read the same parts: numbers differ a little otherwise."""
    import mlx.core as mx

    _, _, chat = ask(backend, [user("Eins")], "k0", commit="k1")

    def answer(b, messages, stop=None):
        mx.random.seed(7)
        prompt = b.render_prompt([{"role": "system", "content": SYSTEM}, *messages], False)
        chunks = list(b.stream(prompt, 12, sampling=sampling_for("normal", False), cache=CacheUse("", prefix=True), stop=stop))
        text = "".join(c.text for c in chunks)
        if chunks:
            sent = Letters().encode(prompt)
            assert b.shared.session.tokens[:len(sent)] == sent and len(sent) < len(b.shared.session.tokens) <= len(sent) + 12
        return text, chunks[-1].prompt_tokens if chunks else 0

    def cold(messages):
        other = TinyBackend(tmp_path / "other", tiny)
        other.load()
        return answer(other, messages)

    history = [user("Lies die Datei.")]
    first = answer(backend, history)
    assert first == cold(history) and first[1] > 2048
    history += [{"role": "assistant", "content": first[0]}, user("Ergebnis: 42")]
    second = answer(backend, history)
    assert second[1] < 200
    # Stop while reading a long result, then the same request again
    history += [{"role": "assistant", "content": "anders"}, user("Zeile. " * 700)]
    assert answer(backend, history, stop=StopAfter(1)) == ("", 0)
    assert answer(backend, history)[1] < 3500  # the first part of the result was not read twice
    # another task keeps the system message
    other_task = [user("Ganz etwas anderes")]
    again = answer(backend, other_task)
    assert again[0] == cold(other_task)[0] and again[1] < 200
    assert backend.session.key == "k1" and same(held(backend), chat)
    backend.drop_prefix()
    assert backend.shared.session is None and backend.session is not None
    backend.unload()
    assert backend.session is None


def test_the_penalty_window_covers_what_the_cache_holds(tiny):
    import mlx.core as mx
    from mlx_lm.sample_utils import make_logits_processors

    penalty = make_logits_processors(presence_penalty=1.5, presence_context_size=PRESENCE_CONTEXT)[0]
    tokens = list(range(100, 300))
    for split in (1, 63, 64, 65, 199):
        wrapped = _penalty_with_context(penalty, tokens[:-split][-PRESENCE_CONTEXT:])
        assert mx.array_equal(wrapped(mx.array(tokens[-split:]), mx.zeros((1, 1000))), penalty(mx.array(tokens), mx.zeros((1, 1000))))
    assert _penalty_with_context(penalty, []) is penalty


def test_the_event_reader_keeps_unusual_line_separators():
    """The random model below sometimes writes U+0085: that is text, not the end of a line."""
    import httpx

    text = "a\x85b\u2028c"
    body = "event: token\r\ndata: " + json.dumps({"text": text}, ensure_ascii=False) + "\r\n\r\n"
    assert read_sse(httpx.Response(200, content=body.encode())) == [("token", {"text": text})]


def test_a_chat_with_the_real_backend(tiny, settings, fake_engine, tmp_path):
    from conftest import KeepAwake, quiet_betrieb
    from fastapi.testclient import TestClient
    from studio_server.app import create_app

    b = TinyBackend(tmp_path / "tiny", tiny)
    app = create_app(settings, llm_backend=b, engine=fake_engine.make(settings.arbeit_dir), retry_seconds=0.05,
                     tick_seconds=0.05, betrieb=quiet_betrieb(settings.home), keep_awake=KeepAwake(enabled=False),
                     helper_backend=None)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as client:
        chat = client.post("/api/chats").json()["id"]
        send(client, chat, "Eins")
        assert b.read[-1] > 500
        stream(client, f"/api/chats/{chat}/regenerate")
        assert b.read[-1] == length("Eins")
        send(client, chat, "Zwei")
        assert b.read[-1] < 100

        # Stop while a long question is read: no answer, and the next try reads only the question
        long = "Lies das. " * 600
        b.stop_after = 2
        done = send(client, chat, long)[-1]
        assert done[0] == "done" and done[1]["stats"]["finish_reason"] == "stopped" and done[1]["message"] is None
        stream(client, f"/api/chats/{chat}/regenerate")
        assert length(long) <= b.read[-1] <= length(long) + 1

        assert client.delete(f"/api/chats/{chat}").status_code == 204
        wait_for(lambda: b.session is None)
