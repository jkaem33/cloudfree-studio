from types import SimpleNamespace

import pytest

from studio_server import catalog, hub
from studio_server.llm import LLMService


@pytest.mark.parametrize("battery, free", [(False, 3), (False, 7), (True, 12)])
def test_context_is_the_documented_one_whatever_the_battery_and_memory(fake_llm, battery, free):
    """3.0 first lowered it to 24k or 32k: with the 20 GB model loaded on a 32 GB Mac that hit every
    longer chat, which then counted as full."""
    llm = LLMService(fake_llm)
    llm.resources = SimpleNamespace(on_battery=battery, memory={"available": free * 1024**3, "pressure": "kritisch"})
    assert llm.context_limit == 65536
    fake_llm.ctx_size = 4096
    assert llm.context_limit == 4096


@pytest.mark.parametrize("names,role", [
    (["vits-piper-de_DE-voice-medium.tar.bz2"], "tts"),
    (["vocals.onnx", "accompaniment.onnx"], "music"),
])
def test_audio_revision_and_components(names, role):
    info = {"sha": "a"*40, "cardData": {"license": "mit"}, "siblings": [
        {"rfilename": name, "size": 20, "lfs": {"sha256": "e"*64}} for name in names]}
    pack, = hub.search("demo/test", "auto", metadata=info)["files"]
    entry = pack.entry(catalog.load())
    assert entry.role == role
    assert [p.path for p in entry.files] == names
    assert all(info["sha"] in p.url for p in entry.files)
    assert pack.entry(catalog.load()).id != pack.model_copy(update={"revision": "b"*40}).entry(catalog.load()).id
    info["siblings"][0]["rfilename"] = "../bad.onnx"
    assert not hub.search("demo/test", "auto", metadata=info)["files"]


@pytest.mark.parametrize("name", ["flux-2-klein-4b-q8p-drawthings", "wan-2.1-t2v-1.3b", "wan-2.2-ti2v-5b"])
def test_hub_native_package(client, settings, monkeypatch, name):
    base = catalog.load().get(name)
    primary = base.files[0]
    row = {"rfilename": primary.path, "size": primary.size, "lfs": {"sha256": primary.sha256}}
    info = {"sha": "a"*40, "cardData": {"license": base.license["name"]}, "siblings": [row]}
    monkeypatch.setattr(hub, "fetch", lambda *a, **kw: info)
    api = "/api/models/hub/"
    files = client.post(api+"search", json={"query": "demo/native", "format": "auto"}).json()["files"]
    item, = files
    uid = client.post(api+"register", json=item).json()["id"]
    registered = hub.combined(settings).get(uid)
    assert registered.files[1:] == base.files[1:]
    assert registered.role == base.role and registered.raw["workspace_profile"]
    assert registered.path != base.path
    row["lfs"]["sha256"] = "0"*64
    assert client.post(api+"register", json=item).status_code == 409


def test_scheduled_graph_validation_and_execution(client):
    def node(index, *parents, kind="unique", **values):
        return dict(id=index, parents=list(parents), kind=kind, **{
            "repeat": 1, "retries": 0, "condition": "", "invert": False, "instruction": "", **values})

    path = "/api/workspace/schedules"
    graph = [node(1), node(2, 1, kind="sortLines"), node(3, 1, condition="B", invert=True),
             node(4, 2, 3, kind="substitute", repeat=2, instruction="{{iteration}} {{input}}!{{3}}")]
    spec = dict(name="Test", minutes=15, text="B\nA\nA", graph=graph)
    assert client.post(path, json=spec).status_code == 422
    spec["approved"] = True
    for invalid in [[], [node(1, 1)], [node(1), node(1)], [node(1, kind="shell")],
                    [node(1, kind="infer")], [node(1, retries=3)], [node(1), node(2, 1, 1)]]:
        assert client.post(path, json=dict(spec, graph=invalid)).status_code == 422
    assert client.post(path, json=dict(spec, steps=["x"])).status_code == 422
    row, = client.post(path, json=spec).json()
    task = client.app.state.schedules
    task.save([dict(row, next=0)])
    client.portal.call(task.tick)
    assert task.read()[0]["history"][0]["text"] == "2 1 A\nB!!"


def test_graph_retries_and_cancellation():
    import asyncio

    from studio_server.schedules import Run, Spec, execute_graph, substitute

    spec = Spec(name="Test", minutes=15, approved=True, text="x", graph=[
        dict(id=1, parents=[], kind="infer", instruction="Read", repeat=2, retries=1, condition="", invert=False)])
    calls = []

    async def infer(instruction, text, profile, run):
        calls.append(text)
        if len(calls) == 1:
            raise OSError()
        return dict(model="test", text=text+"!")

    run = Run()
    assert asyncio.run(execute_graph(spec, "x", infer, run, {})) == "x!!"
    run.stopped = True
    assert asyncio.run(execute_graph(spec, "x", infer, run, {})) == ""
    assert calls == ["x", "x", "x!"]
    with pytest.raises(ValueError):
        substitute("{{input}}"*50, {"input": "a"*3000})
