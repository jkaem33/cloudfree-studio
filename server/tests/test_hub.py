import httpx
import pytest

from studio_server import hub


def test_discovery_pin_and_restart(client, settings, monkeypatch):
    metadata = {
        "sha": "a" * 40, "cardData": {"license": "apache-2.0"},
        "siblings": [{"rfilename": name, "size": 1234, "lfs": {"sha256": "b" * 64}}
                     for name in ["model.gguf", "../escape.gguf", "model.py", "mmproj.gguf",
                                  "model-00001-of-00002.gguf"]],
    }
    monkeypatch.setattr(hub, "fetch", lambda path, **params: metadata if path else [{"id": "test/model"}])
    api = "/api/models/hub/"
    assert client.post(api + "search", json={"query": "test"}).json()["repos"] == ["test/model"]
    result = client.post(api + "search", json={"query": "https://huggingface.co/test/model"})
    file, vision = result.json()["files"]
    assert vision["projector"]["filename"] == "mmproj.gguf"
    vision_id = client.post(api + "register", json=vision).json()["id"]
    assert hub.combined(settings).get(vision_id).vision
    assert file["filename"] == "model.gguf"
    assert client.post(api + "register", json={**file, "size": 111}).status_code == 409
    registered = client.post(api + "register", json=file)
    uid = registered.json()["id"]
    entry = hub.combined(settings).get(uid)
    assert entry.files[0].url == f"https://huggingface.co/test/model/resolve/{metadata['sha']}/model.gguf"
    assert client.get("/api/models/" + uid).json()["recommended"] is False
    assert client.post("/api/models/" + uid + "/download", json={}).status_code == 409
    metadata["pipeline_tag"] = "text-to-image"
    assert hub.search("test/model")["files"] == []
    metadata.pop("pipeline_tag")
    # A damaged list no longer blocks every new model: it is set aside, unchanged, and reported
    hub.registry(settings).write_text("{")
    assert client.post(api + "register", json=file).status_code == 200
    assert hub.combined(settings).get(uid)
    aside = [p for p in settings.broken_dir.iterdir() if p.name.startswith("hub-models")]
    assert [p.read_text() for p in aside] == ["{"]
    assert any("hub-models" in str(item) for item in client.get("/api/status").json()["betrieb"]["broken_files"])
    metadata["gated"] = True
    assert client.post(api + "register", json=file).status_code == 409


@pytest.mark.parametrize("answer,status,words", [
    (httpx.ConnectError("no route"), 502, "internet connection"),
    (httpx.Response(404), 404, "no public model"),
    (httpx.Response(401), 404, "no public model"),
    (httpx.Response(307, headers={"location": "/api/models/new/name"}), 502, "new name"),
    (httpx.Response(429), 429, "Wait a few minutes"),
    (httpx.Response(503), 502, "usable answer"),
    (httpx.Response(200, text="<html>"), 502, "usable answer"),
])
def test_search_names_the_cause(client, monkeypatch, answer, status, words):
    def reply(request):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(hub.model_download, "make_client", lambda: httpx.Client(transport=httpx.MockTransport(reply)))
    r = client.post("/api/models/hub/search", json={"query": "demo/model"}, headers={"X-Cloudfree-Lang": "en"})
    assert (r.status_code, words in r.json()["detail"]) == (status, True), r.text


@pytest.mark.parametrize("query", ["https://huggingface.co/demo", "https://example.org/demo/model", "a/b/c"])
def test_search_says_that_a_link_is_invalid(client, monkeypatch, query):
    monkeypatch.setattr(hub, "fetch", lambda *a, **k: pytest.fail("no request for an invalid link"))
    for lang, words in (("en", "not a link"), ("de", "kein Link")):
        r = client.post("/api/models/hub/search", json={"query": query}, headers={"X-Cloudfree-Lang": lang})
        assert r.status_code == 422 and words in r.json()["detail"]


def test_branch_keeps_source(client):
    chat = client.post("/api/chats").json()["id"]
    path = "/api/chats/" + chat
    client.post(path + "/messages", json={"content": "first"})
    source = client.get(path).json()
    first = source["messages"][0]
    branch = client.post(path + "/branch/" + first["id"]).json()
    assert branch["id"] != chat
    assert branch["messages"] == [first]
    assert client.get(path).json()["messages"] == source["messages"]


def test_office_exports(client):
    import io
    import zipfile
    from xml.etree import ElementTree

    chat = client.post("/api/chats").json()["id"]
    path = "/api/chats/" + chat
    client.post(path + "/messages", json={"content": "=1+2 & <x>"})
    for fmt in ("xlsx", "docx"):
        response = client.get(path + "/office/" + fmt)
        assert response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            roots = [ElementTree.fromstring(archive.read(name)) for name in archive.namelist()]
            assert any("=1+2 & <x>" in "".join(root.itertext()) for root in roots)
            assert all(not root.findall(".//{*}f") for root in roots)


def test_models_location(tmp_path, monkeypatch):
    from studio_server.config import load_settings

    external = tmp_path / "external"
    external.mkdir()
    monkeypatch.setenv("STUDIO_MODELS_DIR", str(external))
    settings = load_settings(home=tmp_path / "home")
    assert settings.models_dir == external
    assert settings.model_dir.parent == settings.engine_models_dir.parent == external


def test_mlx_bundles_and_rejected_code(client, settings, monkeypatch):
    import json
    from hashlib import sha256

    for fmt in ("mlx", "whisper"):
        config = ({"n_mels": 80, "n_audio_ctx": 1500, "n_text_ctx": 448} if fmt == "whisper"
                  else {"model_type": "llama", "quantization": {"bits": 4}})
        weights = "weights.safetensors" if fmt == "whisper" else "model.safetensors"

        def fake(path, raw=False, config=config, weights=weights, **params):
            data = json.dumps(config).encode()
            if raw:
                return data if path.endswith("config.json") else b"{}"
            return {"sha": "a" * 40, "cardData": {"license": "mit"}, "siblings": [
                {"rfilename": "config.json", "size": len(data)},
                {"rfilename": "tokenizer.json", "size": 2},
                {"rfilename": weights, "size": 100, "lfs": {"sha256": "b" * 64}},
                {"rfilename": "custom.py", "size": 30}]}

        monkeypatch.setattr(hub, "fetch", fake)
        path = "/api/models/hub/"
        query = {"query": "test/model", "format": fmt}
        item, = client.post(path + "search", json=query).json()["files"]
        registered = client.post(path + "register", json=item)
        assert registered.status_code == 200, registered.text
        entry = hub.combined(settings).get(registered.json()["id"])
        assert entry.backend == "mlx" and entry.platforms == ("macos-arm64",)
        assert entry.files[0].sha256 == sha256(json.dumps(config).encode()).hexdigest()
        assert all(not f.path.endswith(".py") for f in entry.files)
        for size in ({"num_hidden_layers": 10**9}, {"text_config": {"num_hidden_layers": 10**9}}):
            config.update(size)
            assert not client.post(path + "search", json=query).json()["files"]
            config.pop(next(iter(size)))
        assert client.post(path + "search", json=query).json()["files"]
        config["model_file"] = "custom.py"
        assert not client.post(path + "search", json=query).json()["files"]


def test_an_mlx_model_needs_the_tokenizer_file_that_studio_checks(monkeypatch):
    monkeypatch.setattr(hub, "fetch", lambda *_, **__: b'{"model_type": "llama", "quantization": {}}')
    for name, offered in (("tokenizer.json", True), ("tokenizer.model", False)):
        info = {"sha": "a" * 40, "siblings": [{"rfilename": "config.json", "size": 43}, *(
            {"rfilename": file, "size": 100, "lfs": {"sha256": "b" * 64}} for file in (name, "model.safetensors"))]}
        assert bool(hub.mlx_bundle("test/model", info, "mit", "mlx")) == offered


def test_a_config_nested_without_end_is_refused(client, monkeypatch):
    raw = b"[" * 200_000
    info = {"sha": "a" * 40, "cardData": {"license": "mit"}, "siblings": [
        {"rfilename": "config.json", "size": len(raw)}, {"rfilename": "tokenizer.json", "size": 2},
        {"rfilename": "model.safetensors", "size": 100, "lfs": {"sha256": "b" * 64}}]}
    monkeypatch.setattr(hub, "fetch", lambda path, raw=False, _raw=raw, **_: _raw if raw else info)
    assert hub.mlx_bundle("test/model", info, "mit", "mlx") is None


def test_a_prepared_page_cannot_cause_thousands_of_requests(monkeypatch):
    asked = []

    def fetch(path, raw=False, **_):
        asked.append(path)
        return b"wrong size"

    monkeypatch.setattr(hub, "fetch", fetch)
    info = {"sha": "a" * 40, "siblings": [
        {"rfilename": f"m{i}-{name}", "size": 20, **({} if name == "tokens.txt" else {"lfs": {"sha256": "b" * 64}})}
        for i in range(300) for name in ("encoder.onnx", "decoder.onnx", "tokens.txt")]}
    assert hub.whisper_packs("demo/sherpa-onnx-whisper-x", info, "mit") == []
    assert len(asked) == 50


def test_large_whisper_models_need_all_their_files(monkeypatch):
    monkeypatch.setattr(hub, "fetch", lambda *_, **__: b"x" * 20)

    def names(*files):
        info = {"sha": "a" * 40, "siblings": [
            {"rfilename": name, "size": 20, **({} if name.endswith(".txt") else {"lfs": {"sha256": "b" * 64}})} for name in files]}
        return [pack.filename for pack in hub.whisper_packs("demo/sherpa-onnx-whisper-turbo", info, "mit")]
    small = ["turbo-encoder.int8.onnx", "turbo-decoder.int8.onnx"]
    large = ["turbo-tokens.txt", "turbo-encoder.onnx", "turbo-decoder.onnx", *small]
    assert names(*large) == ["turbo-decoder.onnx", "turbo-decoder.int8.onnx"]
    # The weights of the large one are in a file of their own, which Studio would not load
    assert names(*large, "turbo-encoder.weights") == ["turbo-decoder.int8.onnx"]


def test_image_variants_use_only_the_matched_profile(client, monkeypatch, settings):
    def fetch(path, **params):
        return {"sha": "c" * 40, "cardData": {"license": "apache-2.0"}, "siblings": [
            {"rfilename": name, "size": 2000000000, "lfs": {"sha256": "d" * 64}}
            for name in ("z_image_turbo-Q8_0.gguf", "flux-2-klein-4b-Q4_0.gguf", "model.gguf")]}
    monkeypatch.setattr(hub, "fetch", fetch)
    path = "/api/models/hub/"
    result = client.post(path + "search", json={"query": "leejet/Z-Image-Turbo-GGUF", "format": "image"})
    image, = result.json()["files"]
    registered = client.post(path + "register", json=image)
    entry = hub.combined(settings).get(registered.json()["id"])
    assert entry.role == "image" and entry.backend == "sdcpp"
    assert entry.sdcpp["presets"]["entwurf"]["diffusion_model"] == "z_image_turbo-Q8_0.gguf"
    assert entry.size == image["size"]
    assert entry.files[1:] == hub.catalog.load().get("z-image-turbo-sdcpp").files[1:]


def test_qwen_vision_requires_known_processor(monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace

    config = b'{"model_type":"qwen3_5","vision_config":{},"quantization":{"bits":4}}'
    data = {"config.json": config, "model.safetensors": b"data", "tokenizer.json": b"{}",
            "chat_template.jinja": b"template", "processor_config.json": b"{}",
            "preprocessor_config.json": b"{}", "video_preprocessor_config.json": b"{}",
            "vocab.json": b"{}", "tokenizer_config.json": b"{}"}
    info = {"sha": "a" * 40, "cardData": {"license": "mit"}, "pipeline_tag": "image-text-to-text",
            "siblings": [{"rfilename": name, "size": len(value), "lfs": {"sha256": sha256(value).hexdigest()}}
                         for name, value in data.items()]}
    monkeypatch.setattr(hub, "fetch", lambda path, raw=False, **kw: data[path.split("/")[-1]] if raw else info)
    assert not hub.search("test/model", "mlx")["files"]
    files = [SimpleNamespace(path=name, sha256=sha256(value).hexdigest()) for name, value in data.items()]
    known = SimpleNamespace(vision=True, backend="mlx", files=files)
    monkeypatch.setattr(hub.catalog, "load", lambda: SimpleNamespace(entries=[known]))
    bundle, = hub.search("test/model", "mlx")["files"]
    assert bundle.vision and len(bundle.parts) == len(data)
    info["siblings"][3]["lfs"]["sha256"] = "a" * 64
    assert not hub.search("test/model", "mlx")["files"]


def test_multi_file_gguf_and_projectors(client, settings, monkeypatch):
    from studio_server.llm_llamacpp import find_gguf

    names = ["q4/demo-00002-of-00002.gguf", "q4/demo-00001-of-00002.gguf",
             "mmproj-f16.gguf", "mmproj-q8.gguf", "../hidden.gguf", "bad-00001-of-00003.gguf"]
    info = {"sha": "a"*40, "cardData": {"license": "mit"}, "siblings": [
        {"rfilename": name, "size": 20, "lfs": {"sha256": str(i)*64}} for i, name in enumerate(names)]}
    monkeypatch.setattr(hub, "fetch", lambda *a, **k: info)
    api = "/api/models/hub/"
    files = client.post(api+"search", json={"query": "demo/model"}).json()["files"]
    assert len(files) == 3 and all(len(f["shards"]) == 1 for f in files)
    vision = files[-1]
    result = client.post(api+"register", json=vision)
    assert result.status_code == 200, result.text
    item = hub.combined(settings).get(result.json()["id"])
    assert item.vision and len(item.files) == 3 and item.size == 60
    assert item.files[1].url.endswith("/q4/demo-00002-of-00002.gguf")
    folder = settings.models_dir / item.path
    folder.mkdir(parents=True)
    for part in item.files:
        (folder / part.path).write_bytes(b"fixture")
    model, mmproj = find_gguf(folder)
    assert model.name == "model-00001-of-00002.gguf" and mmproj.name == "mmproj.gguf"
    info["siblings"].pop(0)
    assert client.post(api+"register", json=vision).status_code == 409
    assert not hub.search("demo/model")["files"]


def test_embedding_registration_and_switch(client, settings, monkeypatch):
    import hashlib

    data = b"GGUF fixture"
    info = {"sha": "a"*40, "cardData": {"license": "mit", "base_model": "Qwen/Qwen3-Embedding-0.6B"},
            "pipeline_tag": "feature-extraction", "siblings": [
        {"rfilename": "Q4.gguf", "size": len(data), "lfs": {"sha256": hashlib.sha256(data).hexdigest()}}]}
    monkeypatch.setattr(hub, "fetch", lambda *a, **k: info)
    api = "/api/models/"
    file, = client.post(api+"hub/search", json={"query": "demo/model", "format": "embedding"}).json()["files"]
    assert not hub.search("demo/model")["files"]
    uid = client.post(api+"hub/register", json=file).json()["id"]
    item = hub.combined(settings).get(uid)
    assert uid not in client.get(api+"recommendations").json()["presets"]["recommended"]["ids"]
    assert item.role == "embedding" and uid.startswith("hf-embed-")
    manager = client.app.state.studio.models
    path = manager.dirs.target(item, item.files[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    selection = {"role": "embedding", "id": uid}
    assert client.post(api+"active", json=selection).status_code == 409
    manager.accept_license(uid)
    assert client.post(api+"active", json=selection).status_code == 409
    manager.record_verified(path, item.files[0].sha256)
    r = client.post(api+"active", json=selection)
    assert r.status_code == 200 and r.json()["model"]["active"], r.text
    assert client.app.state.studio.wissen.embed_model_name == uid
    info["cardData"]["base_model"] = "other"
    assert not hub.search("demo/model", "embedding")["files"]


def test_sherpa_pack_signatures(client, monkeypatch, settings):
    from hashlib import sha256

    data = b"tokens"
    info = {"sha": "a"*40, "cardData": {"license": "mit"}, "siblings": [
        {"rfilename": "base-"+name, "size": 20, "lfs": {"sha256": "b"*64}}
        for name in ("encoder.int8.onnx", "decoder.int8.onnx", "decoder.onnx", "custom.py")]}
    info["siblings"].append({"rfilename": "base-tokens.txt", "size": len(data)})
    monkeypatch.setattr(hub, "fetch", lambda path, raw=False, **kw: data if raw else info)
    api = "/api/models/hub/"
    file, = client.post(api+"search", json={"query": "demo/sherpa-onnx-whisper-base", "format": "asr"}).json()["files"]
    uid = client.post(api+"register", json=file).json()["id"]
    item = hub.combined(settings).get(uid)
    assert item.role == "asr" and len(item.files) == 3
    assert item.files[2].sha256 == sha256(data).hexdigest()
    info["siblings"].pop()
    assert client.post(api+"register", json=file).status_code == 409


def test_external_diffusion_family_rechecked_on_registration(client, settings, monkeypatch):
    metadata = {"sha": "a" * 40, "pipeline_tag": "text-to-image",
                "cardData": {"license": "apache-2.0", "base_model": ["Tongyi-MAI/Z-Image-Turbo"]},
                "siblings": [{"rfilename": name, "size": 5000000000, "lfs": {"sha256": "b" * 64}}
                             for name in ("Z-Image-Turbo-Q6_K.gguf", "flux-2-klein-4b-Q6_K.gguf", "other.gguf")]}
    monkeypatch.setattr(hub, "fetch", lambda path, **params: metadata)
    query = {"query": "https://huggingface.co/example/image", "format": "image"}
    api = "/api/models/hub/"
    item, = client.post(api+"search", json=query).json()["files"]
    assert item["filename"] == "Z-Image-Turbo-Q6_K.gguf"
    result = client.post(api+"register", json=item)
    entry = hub.combined(settings).get(result.json()["id"])
    assert entry.files[0].url.endswith("/" + "a"*40 + "/" + item["filename"])
    assert entry.files[1:] == hub.catalog.load().get("z-image-turbo-sdcpp").files[1:]
    metadata["cardData"]["base_model"] = "unknown/model"
    assert client.post(api+"register", json=item).status_code == 409


def test_hub_mlx_cache_follows_the_tokenizer(tmp_path, monkeypatch):
    from studio_server.llm import MlxBackend, CacheUse
    backend = MlxBackend(tmp_path / "hf-gemma")
    monkeypatch.setattr(backend, "_encode", lambda value: list(value.encode()))
    cache = CacheUse("chat", append_user="Hallo")
    prefix = list(b"<start_of_turn>user")
    assert backend._continuation("<start_of_turn>user Hallo", prefix, cache) == list(b" Hallo")
    assert backend._continuation("<start_of_turn>user", prefix, cache) is None
    assert backend._continuation("<different>", prefix, cache) is None


def test_catalog_mlx_processor_hashes(monkeypatch):
    import json
    from hashlib import sha256
    from dataclasses import replace
    base = hub.catalog.load()
    for family in base.mlx_processors:
        expected = base.mlx_processors[family]
        data = {filename: b"{}" for filename in expected}
        data["config.json"] = json.dumps(dict(model_type=family, vision_config={}, quantization={"bits": 4})).encode()
        data["model.safetensors"] = b"fixture"
        info = {"sha": "a"*40, "cardData": {"license": "test"}, "pipeline_tag": "image-text-to-text",
                "siblings": [{"rfilename": name, "size": len(value), "lfs": {"sha256": sha256(value).hexdigest()}}
                             for name, value in data.items()]}
        monkeypatch.setattr(hub, "fetch", lambda path, raw=False, data=data, info=info, **kw:
                            data[path.split("/")[-1]] if raw else info)
        monkeypatch.setattr(hub.catalog, "load", lambda: base)
        assert not hub.search("demo/model", "mlx")["files"]
        pins = {k: sha256(data[k]).hexdigest() for k in expected}
        local = replace(base, mlx_processors={family: pins})
        monkeypatch.setattr(hub.catalog, "load", lambda local=local: local)
        bundle, = hub.search("demo/model", "mlx")["files"]
        assert bundle.vision and len(bundle.parts) == len(data)
        info["siblings"] = [s for s in info["siblings"] if s["rfilename"] not in ("preprocessor_config.json", "processor_config.json")]
        assert not hub.search("demo/model", "mlx")["files"]


def test_direct_file_and_revision_links():
    info = {"sha": "a"*40, "cardData": {"license": "test"},
            "siblings": [{"rfilename": name, "size": 20, "lfs": {"sha256": "c"*64}}
                         for name in ("llm-q4.gguf", "llm-q8.gguf")]}
    base = "https://huggingface.co/team/name/"
    for path in ["resolve/main/llm-q8.gguf?download=true", "blob/"+"a"*40+"/llm-q8.gguf"]:
        model, = hub.search(base+path, "auto", metadata=info)["files"]
        assert model.filename == "llm-q8.gguf"
    assert not hub.search(base+"tree/"+"b"*40, "auto", metadata=info)["files"]
    assert not hub.search(base+"blob/main/missing.gguf", "auto", metadata=info)["files"]


def test_video_search_revalidates_exact_profile_and_only_returns_video(client, monkeypatch):
    manager = client.app.state.studio.models
    wan = manager.cat.get("wan-2.2-ti2v-5b")
    flux = manager.cat.get("flux-2-klein-4b-q8p-drawthings")
    metadata = {
        "sha": "e"*40, "cardData": {"license": wan.license["name"]},
        "siblings": [{"rfilename": part.path, "size": part.size, "lfs": {"sha256": part.sha256}}
                     for part in (wan.files[0], flux.files[0])],
    }
    monkeypatch.setattr(hub, "fetch", lambda path, **params: metadata)
    query = {"query": "testing/media", "format": "video"}
    path = "/api/models/hub/"
    artifact, = client.post(path+"search", json=query).json()["files"]
    assert artifact["profile"] == wan.id
    assert len(artifact["components"]) == len(wan.files)-1
    metadata["siblings"][0]["lfs"]["sha256"] = "0"*64
    assert not client.post(path+"search", json=query).json()["files"]
    assert client.post(path+"register", json=artifact).status_code == 409
