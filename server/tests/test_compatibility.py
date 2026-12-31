import asyncio
import hashlib
import io
import json
import struct
import sys
import wave
import zipfile
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from studio_server import audio_tools, audio_worker, catalog, compatibility, hub, models


def gguf():
    key = b"general.architecture"
    return (b"GGUF" + struct.pack("<IQQQ", 3, 10, 1, len(key)) + key
            + struct.pack("<IQ", 8, 5) + b"llama")


def test_every_offered_model_has_adapter():
    for item in catalog.load().entries:
        if not item.is_engine and not item.retired:
            assert compatibility.adapter(item), item.id


def test_architecture_and_rejection():
    assert compatibility.gguf_architecture(io.BytesIO(gguf())) == "llama"
    for data in (b"junk", gguf()[:-2], gguf()[:24] + b"\xff" * 8):
        with pytest.raises(ValueError):
            compatibility.gguf_architecture(io.BytesIO(data))


def test_auto_search_multiple_engines_and_diagnostics(client, monkeypatch):
    cfg = b'{"model_type":"llama","quantization":{"bits":4}}'
    info = {"sha": "a"*40, "cardData": {"license": "mit"}, "gguf": {"architecture": "llama"},
            "siblings": [{"rfilename": name, "size": len(data), "lfs": {"sha256": hashlib.sha256(data).hexdigest()}}
                         for name, data in [("model.gguf", gguf()), ("model.safetensors", b"fixture"),
                                            ("config.json", cfg), ("tokenizer.json", b"{}")]]}
    calls = []

    def fetch(path, raw=False, **kw):
        if raw:
            return cfg
        calls.append(path)
        return info
    monkeypatch.setattr(hub, "fetch", fetch)
    api = "/api/models/hub/"
    payload = {"query": "demo/mixed", "format": "auto"}
    variants = client.post(api+"search", json=payload).json()["files"]
    assert calls == ["/demo/mixed"]
    assert {v["compatibility"]["engine"] for v in variants} == {"mlx", "llamacpp"}
    assert all(v["compatibility"]["architecture"] == "llama" for v in variants)
    for variant in variants:
        assert client.post(api+"register", json=variant).status_code == 200
    info["gated"] = True
    assert client.post(api+"search", json=payload).json()["issue"] == "private"
    del info["gated"]
    info["siblings"] = []
    assert client.post(api+"search", json=payload).json()["issue"] == "format"
    del info["cardData"]["license"]
    assert client.post(api+"search", json=payload).json()["issue"] == "license"


def test_stereo_split_no_missing_samples_or_reordered_channels():
    def process(sample_rate, samples):
        # The way back from the spectrum breaks the first and the last samples of a window
        samples = samples.copy()
        samples[:, :1024] = samples[:, -1024:] = 9
        return SimpleNamespace(sample_rate=sample_rate, stems=[SimpleNamespace(data=samples),
                                                               SimpleNamespace(data=-samples)])
    runtime = SimpleNamespace(OfflineSourceSeparationSpleeterModelConfig=lambda **kw: kw,
                              OfflineSourceSeparationModelConfig=lambda **kw: kw,
                              OfflineSourceSeparationConfig=lambda **kw: SimpleNamespace(validate=lambda: True),
                              OfflineSourceSeparation=lambda _: SimpleNamespace(process=process))
    samples = np.random.default_rng(7).uniform(-1, 1, (2, 44100 * 15 + 321)).astype(np.float32)
    result = audio_worker.separate(runtime, ["v", "a"], samples)
    with zipfile.ZipFile(io.BytesIO(result)) as archive:
        for name, sign in (("vocals.wav", 1), ("accompaniment.wav", -1)):
            with wave.open(io.BytesIO(archive.read(name))) as wav:
                assert wav.getframerate() == 44100 and wav.getnchannels() == 2
                actual = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").reshape(-1, 2)
                assert np.array_equal(actual, (sign * samples.T * 32767).astype("<i2"))


def test_music_requires_consent_and_complete_stereo_frames(client):
    endpoint = audio_tools.PREFIX + "music"
    assert client.post(endpoint, content=b"bad").status_code == 422
    assert client.post(endpoint, content=bytes(44100*4)).status_code == 409


@pytest.mark.skipif(sys.platform == "win32", reason="fake server uses a shebang")
def test_real_probe_process_against_fake_engine(settings, monkeypatch):
    from test_llamacpp import install_fake
    monkeypatch.delenv("STUDIO_LLAMA_SERVER", raising=False)
    monkeypatch.delenv("STUDIO_LLM_BACKEND", raising=False)
    install_fake(settings.engine_root)
    manager = models.ModelManager(settings)
    model = manager.cat.get("qwen3.5-2b-gguf")
    data = gguf()
    part = replace(model.files[0], size=len(data), sha256=hashlib.sha256(data).hexdigest())
    model = replace(model, files=(part,), requires=(), memory_bytes=1024)
    path = manager.dirs.target(model, part)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    manager.record_verified(path, part.sha256)
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    from studio_server.workbench import Workbench
    studio = SimpleNamespace(workbench=Workbench(), llm=SimpleNamespace(loaded=True, busy=False),
                             jobs=SimpleNamespace(user_paused=False), update_locked=lambda: False,
                             betrieb=SimpleNamespace(queue_gate=lambda: None, memory_gate=lambda *args: None))
    manager.studio = studio
    asyncio.run(compatibility.run_probe(manager, model))
    assert manager.state.probes[model.id]["result"] == "deferred"
    studio.llm.loaded = False
    asyncio.run(compatibility.run_probe(manager, model))
    assert studio.workbench.holder is None
    assert manager.state.probes[model.id]["result"] == "passed"
    assert manager.entry_view(model)["compatibility"]["level"] == "tested"
    assert models.ModelState(settings.data_path("model_state")).probes[model.id]["architecture"] == "llama"
    path.write_bytes(b"bad")
    assert manager.entry_view(model)["compatibility"]["level"] != "tested"


def test_the_model_check_starts_only_an_approved_image_engine(settings, monkeypatch, tmp_path):
    from studio_server import engine_files
    from studio_server.workbench import Workbench

    manager = models.ModelManager(settings)
    model = next(e for e in manager.cat.entries if compatibility.adapter(e).probe == "mapping" and e.role == "video")
    model = replace(model, requires=(), license={})

    async def checked(*_):
        return True, None

    def refuse(binary):
        raise PermissionError(binary)

    program = tmp_path / "cli"
    program.write_text(f"#!/bin/sh\ntouch {tmp_path}/started\n")
    program.chmod(0o755)
    monkeypatch.setattr(compatibility, "check_files", checked)
    monkeypatch.setattr(compatibility, "unsupported_architecture", lambda e: False)
    monkeypatch.setattr(compatibility.catalog, "entry_fit", lambda *_: {})
    monkeypatch.setattr(engine_files, "verify", refuse)
    seen = []
    monkeypatch.setattr(manager, "record_probe", lambda e, result, *a: seen.append(result))
    manager.studio = SimpleNamespace(
        workbench=Workbench(), llm=SimpleNamespace(loaded=False, busy=False), jobs=SimpleNamespace(user_paused=False),
        update_locked=lambda: False, betrieb=SimpleNamespace(queue_gate=lambda: None),
        engine=SimpleNamespace(binary=program, environment=dict, check=lambda: SimpleNamespace(problems={}, ready=True)))
    asyncio.run(compatibility.run_probe(manager, model))
    assert seen == ["failed"] and not (tmp_path / "started").exists()
    assert manager.studio.workbench.holder is None


def test_a_header_nested_without_end_is_invalid(settings, monkeypatch):
    manager = models.ModelManager(settings)
    entry = manager.cat.get("qwen3.5-4b-mlx")
    monkeypatch.setattr(manager, "entry_verified", lambda e: True)
    monkeypatch.setattr(type(entry), "supports", lambda self, platform: True)
    seen = []
    monkeypatch.setattr(manager, "record_probe", lambda e, result, *a: seen.append(result))
    monkeypatch.setattr(compatibility, "inspect_files", lambda *_: json.loads("[" * 200_000))
    assert asyncio.run(compatibility.check_files(manager, entry)) == (False, None) and seen == ["invalid"]


def test_invalid_safetensors_rejected(tmp_path):
    path = tmp_path / "model.safetensors"
    header = json.dumps({"foo": {"data_offsets": [0, 100000]}}).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"x")
    manager = SimpleNamespace(dirs=SimpleNamespace(target=lambda *_: path))
    with pytest.raises(ValueError):
        compatibility.inspect_files(manager, SimpleNamespace(id="hf-test", files=[
            SimpleNamespace(path=path.name, size=path.stat().st_size)]))


def test_unknown_mlx_architecture_and_disk_limit(client, monkeypatch):
    manager = client.app.state.studio.models
    e = manager.cat.get("qwen3.5-4b-mlx")
    item = replace(e, role="chat", raw={"architecture": "unknown_test_only"})
    monkeypatch.setattr(compatibility, "mlx_architectures", lambda: {"llama"})
    assert compatibility.unsupported_architecture(item)
    e = manager.cat.get("spleeter-2stems")
    report = compatibility.report(manager, e, manager.hw, "missing", False, 1)
    assert report["level"] == "limited" and report["reason"] == "space"


@pytest.mark.parametrize("fit, short", [("tight", True), ("cpu", False), ("partial", False)])
def test_slow_is_not_short_of_memory(client, monkeypatch, fit, short):
    manager = client.app.state.studio.models
    e = manager.cat.get("qwen3.5-2b-gguf")
    monkeypatch.setattr(compatibility.catalog, "entry_fit", lambda *_: {"fit": fit})
    monkeypatch.setattr(compatibility.catalog, "engine_for", lambda *_: manager.cat.get("spleeter-2stems"))
    assert (compatibility.report(manager, e, manager.hw, "missing", False, 10**12)["reason"] == "resources") is short


def test_video_profile_and_staging(client, monkeypatch, tmp_path):
    from studio_server import creative, engine
    e = catalog.load().get("wan-2.1-t2v-1.3b")
    item = creative.Checkpoint(name=e.id, file=e.files[0].path, sha256=e.files[0].sha256,
                               kind="video", license=e.license["name"])
    body = creative.Render(name=e.id, prompt="test", sha256=item.sha256, license=item.license, consent=True)
    monkeypatch.setattr(creative, "stage_models", lambda root, *_, **__: root)
    backend = client.app.state.studio.engine
    argv, output = creative.command(backend, item, body, tmp_path, e, tmp_path)
    assert output.suffix == ".mp4" and not engine.offline_violation(argv)
    assert argv[argv.index("--steps") + 1] == "30"
    with pytest.raises(ValueError):
        creative.command(backend, item, body.model_copy(update={"image": "AA=="}), tmp_path, e, tmp_path)


def test_piper_selects_only_catalog_voices(client, monkeypatch):
    async def execute(request, action, files, data, count):
        assert action == "tts" and len(files) == 1
        assert json.loads(data)["voice"].split("-")[1] in files[0].name
        return b"RIFF1234WAVE"
    manager = client.app.state.studio.models
    monkeypatch.setattr(manager, "entry_verified", lambda e: True)
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    monkeypatch.setattr(audio_tools, "execute", execute)
    for name in ("kerstin", "siwis", "paola", "davefx", "pim", "faber", "missing"):
        res = client.post(audio_tools.PREFIX+"tts", json={"voice": "piper-"+name, "text": "Test"})
        assert res.status_code == (422 if name == "missing" else 200)
