"""Workflow steps: Stop reaches the model, a step can borrow a model, cut answers say so."""
import hashlib
import json
import threading
import time
from dataclasses import replace

import pytest
from conftest import FakeLLM
from fastapi.testclient import TestClient

from studio_server import catalog, hub, llm, llm_backends

pytestmark = pytest.mark.usefixtures("on_mac")  # MLX and Draw Things; the PC path has its own tests


def wait_for(check, seconds=5.0):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def chat_entry(eid, name):
    body = name.encode()
    return {
        "id": eid, "name": name, "variant": "4-bit", "role": "chat", "roles": ["chat"], "format": "mlx", "backend": "mlx",
        "root": "models", "path": name, "bundle": "extra",
        "files": [{"path": "config.json", "url": f"https://huggingface.co/org/{eid}/resolve/{'0' * 40}/config.json",
                   "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}],
        "license": {"id": "apache-2.0", "name": "Apache License 2.0", "url": "https://www.apache.org/licenses/LICENSE-2.0",
                    "requires_acceptance": False},
        "platforms": ["macos-arm64"], "min_ram_gb": 1, "recommended_ram_gb": 1, "description": {"en": name, "de": name}}, body


@pytest.fixture
def rig(make_app, settings, fake_llm, monkeypatch, tmp_path):
    """Studio with two installed chat models: Alpha is the chosen one (fake_llm), Beta another."""
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(tmp_path / "trash"))
    pairs = [chat_entry("alpha", "Alpha"), chat_entry("beta", "Beta")]
    found = catalog.parse({"schema": 1, "updated": "test", "hosts": ["huggingface.co"], "redirect_hosts": [],
                           "models": [raw for raw, _ in pairs]})
    monkeypatch.setattr(catalog, "load", lambda path=None: found)
    monkeypatch.setattr(hub, "combined", lambda settings: found)
    for raw, body in pairs:
        folder = settings.models_dir / raw["path"]
        folder.mkdir(parents=True)
        (folder / "config.json").write_bytes(body)
    state = settings.data_path("model_state")
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"active": {"chat": "alpha"}, "onboarding_done": True}))
    beta = FakeLLM(fake_llm.log)
    beta.script = ["from beta"]
    fake_llm.script = ["from alpha"]
    monkeypatch.setattr(llm_backends, "create_llm_backend", lambda settings, **kw: beta)
    app = make_app()
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as client:
        client.studio = app.state.studio
        client.beta = beta
        assert client.studio.models.active_chat == "alpha"
        yield client


def step(client, **body):
    return client.post("/api/workspace/step", json={"instruction": "Write", "text": "text", **body})


class Leaver:
    """The caller of a step: a browser that goes away or a schedule that is paused."""

    def __init__(self):
        self.stopped = False

    async def is_disconnected(self):
        return self.stopped


def start(client, caller):
    """Runs a step on the server's loop like a schedule does."""
    return client.portal.start_task_soon(client.app.state.schedules.infer, "Write", "text", "normal", caller)


def test_stop_reaches_a_model_that_writes_without_a_pause(rig, fake_llm):
    fake_llm.script = ["x"] * 3000  # 30 seconds without the stop
    fake_llm.token_delay = 0.01
    caller = Leaver()
    answer = start(rig, caller)
    wait_for(lambda: fake_llm.yielded >= 5)
    caller.stopped = True
    answer.result(5)
    wait_for(lambda: rig.studio.workbench.holder is None and not rig.studio.llm.busy, 1.0)
    assert fake_llm.yielded < 600
    assert rig.studio.local_api.active == 0


def test_switching_the_local_api_off_leaves_a_step_alone(rig, fake_llm):
    fake_llm.script = ["x"] * 60
    fake_llm.token_delay = 0.01
    answer = start(rig, Leaver())
    wait_for(lambda: fake_llm.yielded >= 5)
    rig.studio.local_api.set_enabled(False)
    assert answer.result(5)["text"] == "x" * 60


def test_an_answer_stopped_by_somebody_else_is_no_result(rig, fake_llm):
    fake_llm.script = ["x"] * 400
    fake_llm.token_delay = 0.01
    answer = start(rig, Leaver())
    wait_for(lambda: fake_llm.yielded >= 5)
    for run in rig.studio.assistant.api_runs.values():
        run.request_stop()
    with pytest.raises(Exception, match="stopped|angehalten"):
        answer.result(5)


def test_a_step_borrows_a_model_without_changing_the_choice(rig, fake_llm, settings):
    saved = settings.data_path("model_state").read_bytes()
    assert step(rig).json() | {"stats": 0} == {"text": "from alpha", "model": "alpha", "truncated": False, "stats": 0}
    answer = step(rig, model="beta").json()
    assert (answer["text"], answer["model"]) == ("from beta", "beta")
    # one model in memory, and the choice is untouched: in memory, on disk and in the interface
    assert not fake_llm.loaded and rig.beta.loaded
    assert rig.studio.models.active_chat == "alpha" and rig.studio.llm.backend is fake_llm
    assert settings.data_path("model_state").read_bytes() == saved
    assert rig.get("/api/models").json()["active"]["chat"] == "alpha"
    # a chat answers with the chosen model again
    chat = rig.post("/api/chats").json()
    with rig.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hello"}) as r:
        assert "from alpha" in r.read().decode()
    assert fake_llm.loaded and not rig.beta.loaded and rig.studio.llm.guest_id is None


def test_a_borrowed_model_stays_for_the_next_step_and_leaves_after_a_moment(rig, fake_llm, monkeypatch):
    rig.studio.llm.set_idle_minutes(0)  # "never unload" is about the chosen model
    monkeypatch.setattr(llm, "GUEST_SECONDS", 0.3)
    step(rig, model="beta")
    step(rig, model="beta")
    assert fake_llm.log.count("llm.load") == 1
    assert rig.delete("/api/models/beta").status_code == 409  # its files are in use
    wait_for(lambda: rig.studio.llm.guest_id is None)
    assert not rig.beta.loaded and rig.studio.llm.state == "unloaded"


def test_a_failing_borrowed_model_leaves_the_choice_alone(rig, fake_llm):
    rig.beta.fail_load = RuntimeError("broken")
    assert step(rig, model="beta").status_code == 500
    assert step(rig, model="nobody").status_code == 404
    assert step(rig).json()["text"] == "from alpha"
    assert rig.studio.models.active_chat == "alpha"


@pytest.mark.parametrize("why", ["load", "gate", "stop", "crash"])
def test_a_borrowed_model_that_does_not_run_can_be_removed(rig, fake_llm, why):
    service = rig.studio.llm
    if why == "crash":  # its process dies while it waits for the next step
        assert step(rig, model="beta").status_code == 200
        rig.beta.alive = lambda: False
    elif why == "gate":
        rig.studio.assistant.load_gate = lambda: "not now"
        assert step(rig, model="beta").status_code == 503
    else:
        rig.beta.fail_load = RuntimeError("broken")
        if why == "load":
            assert step(rig, model="beta").status_code == 500
        else:  # stopped while it loads, and then the loading fails
            rig.beta.load_gate = threading.Event()
            entry, factory = rig.portal.call(rig.studio.models.guest, "beta")
            run = rig.portal.call(lambda: rig.studio.assistant.start_api(
                [{"role": "user", "content": "text"}], False, 20, "normal", kind="workflow", guest=(entry.id, factory)))
            wait_for(lambda: service.state == "loading")
            rig.portal.call(run.request_stop)
            rig.beta.load_gate.set()
            wait_for(lambda: run.finished)
    if why != "crash":
        assert service.guest_id is None
    assert rig.delete("/api/models/beta").status_code == 200
    rig.studio.assistant.load_gate = None
    assert step(rig).json()["text"] == "from alpha"


def test_an_answer_counts_for_the_model_that_gave_it(rig, fake_llm, settings):
    manager = rig.studio.models
    fake_llm.model_dir, rig.beta.model_dir = settings.models_dir / "Alpha", settings.models_dir / "Beta"
    manager.quick_verify()
    step(rig, model="beta")
    assert {k: v["result"] for k, v in manager.state.probes.items()} == {"beta": "passed"}
    step(rig)
    assert {k: v["result"] for k, v in manager.state.probes.items()} == {"beta": "passed", "alpha": "passed"}


def test_changed_files_of_the_chosen_model_block_only_that_model(rig, settings):
    manager = rig.studio.models
    manager.quick_verify()
    chosen = replace(manager.cat.get("alpha"), id="hf-alpha")
    manager.cat = replace(manager.cat, entries=(chosen, manager.cat.get("beta")))
    manager.active_chat = chosen.id
    (settings.models_dir / "Alpha" / "config.json").write_bytes(b"other")
    assert "Alpha" in manager.load_block()
    assert step(rig, model="beta").json()["text"] == "from beta"
    refused = step(rig)
    assert refused.status_code == 503 and "Alpha" in refused.json()["detail"]
    # The check of the image engine blocks every model
    rig.studio.betrieb.engine_check_pid = lambda: 1
    rig.portal.call(rig.studio.llm.unload)
    assert step(rig, model="beta").status_code == 503


def test_switching_models_sends_the_borrowed_one_away(rig, fake_llm):
    step(rig, model="beta")
    assert rig.post("/api/models/active", json={"role": "chat", "id": "beta"}).status_code == 200
    assert rig.studio.llm.guest_id is None and rig.studio.models.active_chat == "beta"
    assert step(rig).json()["text"] == "from beta"


def test_a_cut_answer_says_so_and_goes_on(rig, fake_llm):
    fake_llm.script, fake_llm.finish_reason = ["one two"], "length"
    first = step(rig).json()
    assert first["truncated"] is True and first["text"] == "one two"
    fake_llm.script, fake_llm.finish_reason = [" three", " four\n"], "stop"
    second = step(rig, so_far=first["text"]).json()
    assert second["truncated"] is False and second["text"] == "one two three four\n"
    assert fake_llm.prompts[-1].endswith("</think>\n\n") and fake_llm.calls[-1]["prompt"].endswith("one two")
