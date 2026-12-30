import base64
import hashlib
import io
import json

import pytest
from PIL import Image

from studio_server import creative, engine

pytestmark = pytest.mark.usefixtures("on_mac")  # MLX and Draw Things; the PC path has its own tests


def test_wan_visible_after_verification_and_consent(client, monkeypatch):
    monkeypatch.setattr(creative.platform_support, "IS_MACOS", True)
    manager = client.app.state.studio.models
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.role == "video")
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: False)
    assert client.get(creative.ENDPOINT).json() == []
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    item, text_video = client.get(creative.ENDPOINT).json()
    assert text_video["name"] == "wan-2.1-t2v-1.3b"
    assert item["name"] == "Wan-2.2-TI2V-5B-Q8P"
    assert item["sha256"] == manager.cat.get("wan-2.2-ti2v-5b").files[0].sha256


@pytest.mark.parametrize("kind", ["video", "lora"])
def test_local_renderer(client, monkeypatch, kind):
    monkeypatch.setattr(creative.platform_support, "IS_MACOS", True)
    studio = client.app.state.studio
    backend = studio.engine
    path = creative.ENDPOINT
    folder = backend.models_dir
    assert client.get(path).json() == []
    filename = "wan_v2.2_5b_ti2v_q8p.ckpt" if kind == "video" else "style.ckpt"
    checkpoint = folder / filename
    checkpoint.write_bytes(engine.SQLITE_MAGIC + b"fixture")
    item = dict(name="test", file=filename, kind=kind, license="test", sha256=hashlib.sha256(engine.SQLITE_MAGIC + b"fixture").hexdigest())
    manifest = folder / "studio-creative.json"
    manifest.write_text(json.dumps([{**item, "file": "../escape.ckpt"}]))
    assert client.get(path).json() == []  # a wrong row is left out, it does not hide the other models
    manifest.write_text(json.dumps([item]))
    assert client.get(path).json() == [item]
    payload = dict(name="test", prompt="Cloud", license="test", sha256=item["sha256"])
    assert client.post(path, json=payload).status_code == 422
    payload["consent"] = True
    assert client.post(path, json={**payload, "license": "old"}).status_code == 422
    buf = io.BytesIO()
    Image.new("RGB", (100, 100)).save(buf, "PNG")
    if kind == "video":
        payload["image"] = base64.b64encode(buf.getvalue()).decode()

    async def render(argv, folder, output, progress, callback, cancel):
        assert not engine.offline_violation(argv)
        assert studio.workbench.holder.kind == "bild"
        assert studio.status()["workbench_clip"] is (kind == "video")
        if kind == "video":
            assert argv[argv.index("--cfg") + 1] == "5"
            assert json.loads(argv[argv.index("--config-json") + 1])["sampler"] == engine.SAMPLER_DDIM_TRAILING
            assert argv[argv.index("--frames") + 1] == "17"
            stage = folder / "video-models"
            assert argv[argv.index("--models-dir") + 1] == str(stage)
            (stage / "encoder.ckpt").write_bytes(b"converted")
            if "image" in payload:
                assert float(argv[argv.index("--strength") + 1]) == payload.get("strength", 0.65)
                with Image.open(argv[argv.index("--image") + 1]) as img:
                    dims = creative.VIDEO_SIZES[payload.get("video_size", "832x512")]
                    assert img.size == dims
                    assert int(argv[argv.index("--width") + 1]) == dims[0]
                    assert int(argv[argv.index("--height") + 1]) == dims[1]
            else:
                assert "--image" not in argv and "--strength" not in argv
            output.write_bytes(b"0000ftypisom00000000")
        else:
            config = json.loads(argv[argv.index("--config-json") + 1])
            assert config["loras"][0]["file"] == filename
            if payload.get("styles"):
                assert config["loras"][1] == {"file": "extra.ckpt", "version": "qwen_image_2.1", "weight": .4}
            Image.radial_gradient("L").resize((1024, 1024)).convert("RGB").save(output, "PNG")
        return 2, output

    if kind == "video":
        from types import SimpleNamespace
        parts = [SimpleNamespace(path=filename, sha256=item["sha256"])]
        for aux in ("encoder.ckpt", "decoder.ckpt"):
            (folder / aux).write_bytes(b"fixture")
            parts.append(SimpleNamespace(path=aux, sha256=hashlib.sha256(b"fixture").hexdigest()))
        get = studio.models.cat.get
        monkeypatch.setattr(type(studio.models.cat), "get", lambda self, key: SimpleNamespace(files=parts)
                            if key == "wan-2.2-ti2v-5b" else get(key))
        monkeypatch.setattr(creative.shutil, "disk_usage", lambda path: SimpleNamespace(free=100 * 1024**3))
        monkeypatch.setattr(studio.models, "entry_verified", lambda e: False)
    monkeypatch.setattr(backend, "_run", render)
    result = client.post(path, json=payload)
    assert result.status_code == 200, result.text
    assert result.headers["content-type"] == ("video/mp4" if kind == "video" else "image/png")
    assert studio.workbench.holder is None and studio.status()["workbench_clip"] is False
    if kind == "video":
        assert (folder / "encoder.ckpt").read_bytes() == b"fixture"
        assert client.post(path, json={**payload, "strength": 1}).status_code == 422
        payload["strength"] = 0.45
        assert client.post(path, json=payload).status_code == 200
        assert client.post(path, json={**payload, "video_size": "8192x8192"}).status_code == 422
        for size in creative.VIDEO_SIZES:
            payload["video_size"] = size
            assert client.post(path, json=payload).status_code == 200
        del payload["image"]
        assert client.post(path, json=payload).status_code == 200
    if kind == "lora":
        (folder / "extra.ckpt").write_bytes(checkpoint.read_bytes())
        style = {**item, "file": "extra.ckpt", "name": "extra"}
        manifest.write_text(json.dumps([item, style]))
        payload["styles"] = [{**style, "weight": .4}]
        saved = client.post(path, json={**payload, "gallery": True})
        assert saved.status_code == 200, saved.text
        record, _ = studio.images.by_sheet(int(saved.headers["X-Studio-Sheet"][2:]))
        assert record["prompt"] == "Cloud" and [s["name"] for s in record["styles"]] == ["test", "extra"]
        assert client.post(path, json=payload).status_code == 200
        assert client.post(path, json={**payload, "styles": payload["styles"]*2}).status_code == 422
        # a valid file header: only the checksum is left to notice the change
        (folder / "extra.ckpt").write_bytes(engine.SQLITE_MAGIC + b"changed")
        assert client.post(path, json=payload).status_code == 422
        del payload["styles"]
    checkpoint.write_bytes(engine.SQLITE_MAGIC + b"changed")
    assert client.post(path, json=payload).status_code == 422
    assert studio.workbench.holder is None



@pytest.mark.parametrize("model,steps", [
    ("flux-1-schnell-drawthings", 4),
    ("z-image-turbo-drawthings", 8),
    ("z-image-turbo-q6p-drawthings", 8),
    ("z-image-turbo-i8x-drawthings", 8),
    ("flux-2-klein-4b-q8p-drawthings", 4),
    ("flux-2-klein-4b-q6p-drawthings", 4),
    ("flux-2-klein-4b-i8x-drawthings", 4),
])
def test_native_image_stages_verified_components(client, monkeypatch, model, steps):
    from pathlib import Path
    from types import SimpleNamespace
    monkeypatch.setattr(creative.platform_support, "IS_MACOS", True)
    studio = client.app.state.studio
    manager = studio.models
    entry = manager.cat.get(model)
    root = manager.dirs.install_dir(entry)
    assert root != studio.engine.models_dir
    root.mkdir(exist_ok=True, parents=True)
    from dataclasses import replace
    entry = replace(entry, files=tuple(replace(p, sha256=hashlib.sha256(p.path.encode()).hexdigest())
                                       for p in entry.files))
    monkeypatch.setattr(manager, "cat", replace(manager.cat, entries=tuple(
        entry if e.id == entry.id else e for e in manager.cat.entries)))
    for part in entry.files:
        (root / part.path).write_bytes(part.path.encode())
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.id == entry.id)
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: False)
    assert not client.get(creative.ENDPOINT).json()
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    option, = client.get(creative.ENDPOINT).json()
    assert option["kind"] == "image"
    assert option["steps"] == steps
    assert option["edit"] == model.startswith("flux-2-")
    assert entry.variant in option["label"]
    payload = dict(name=entry.id, prompt="Fixture", license=option["license"], sha256=option["sha256"],
                   consent=True, width=896, height=1216)
    monkeypatch.setattr(creative.shutil, "disk_usage", lambda path: SimpleNamespace(free=100 * 1024**3))

    async def simulate(argv, folder, output, *args):
        assert not engine.offline_violation(argv)
        for key, value in {"--steps": str(steps), "--cfg": "1", "--width": "896", "--height": "1216",
                           "--model": entry.files[0].path}.items():
            assert argv[argv.index(key) + 1] == value
        if payload.get("references"):
            assert argv.count("--image") == 4
            for index in range(3):
                with Image.open(folder / f"ref-{index}.png") as ref:
                    assert ref.size != (896, 1216)
        if "image" in payload:
            assert argv[argv.index("--strength") + 1] == "0.65"
            with Image.open(argv[argv.index("--image") + 1]) as canvas:
                assert canvas.size == (896, 1216)
                assert "exif" not in canvas.info
        else:
            assert "--image" not in argv
        stage = Path(argv[argv.index("--models-dir") + 1])
        assert stage != root and len(list(stage.iterdir())) == len(entry.files)
        (stage / entry.files[1].path).write_bytes(b"split")
        Image.linear_gradient("L").resize((896, 1216)).convert("RGB").save(output)
        return 1, output

    monkeypatch.setattr(studio.engine, "_run", simulate)
    assert client.post(creative.ENDPOINT, json=payload).status_code == 200
    first = studio.jobs.next_sheet
    assert client.post(creative.ENDPOINT, json={**payload, "detail": 101}).status_code == 422
    saved = client.post(creative.ENDPOINT, json={**payload, "gallery": True, "detail": 35, "denoise": 20})
    assert saved.status_code == 200 and saved.headers["X-Studio-Sheet"] == f"B-{first:04d}"
    record, trashed = studio.images.by_sheet(first)
    assert not trashed and record["model"] == entry.files[0].path
    assert record["tuning"] == {"detail": 35, "denoise": 20}
    assert record["steps"] == steps and record["prompt"] == payload["prompt"]
    assert studio.jobs.next_sheet == first + 1
    from conftest import wait_for
    pin = {k: payload[k] for k in ("name", "license", "sha256", "consent")}
    queued = dict(prompt="Fixture", preset="entwurf", native=pin, width=896, height=1216)
    assert client.post("/api/jobs", json={**queued, "native": {**pin, "sha256": "0"*64}}).status_code == 422
    for guard, target in (("entry_verified", manager), ("license_accepted", manager.state)):
        with monkeypatch.context() as patch:
            patch.setattr(target, guard, lambda e: False)
            assert client.post("/api/jobs", json=queued).status_code == 422, guard
    assert client.post(creative.ENDPOINT, json={**payload, "sha256": "0"*64}).status_code == 422
    created = client.post("/api/jobs", json=queued)
    assert created.status_code == 201, created.text
    jid = created.json()["id"]
    try:
        wait_for(lambda: client.get("/api/jobs/" + jid).json()["state"] == "fertig")
    except AssertionError:
        pytest.fail(str(client.get("/api/jobs/" + jid).json()))
    record, _ = studio.images.by_sheet(first+1)
    assert record["model"] == entry.files[0].path and record["steps"] == steps
    assert client.post(creative.ENDPOINT, json={**payload, "image": "broken"}).status_code == 422
    buf = io.BytesIO()
    Image.new("RGB", (200, 200)).save(buf, "PNG")
    payload["image"] = base64.b64encode(buf.getvalue()).decode()
    assert client.post(creative.ENDPOINT, json=payload).status_code == (200 if option["edit"] else 422)
    payload["references"] = [payload["image"]] * 3
    assert client.post(creative.ENDPOINT, json=payload).status_code == (200 if option["edit"] else 422)
    payload["references"].append(payload["image"])
    assert client.post(creative.ENDPOINT, json=payload).status_code == 422
    del payload["references"], payload["image"]
    assert (root / entry.files[1].path).read_bytes() == entry.files[1].path.encode()
    (root / entry.files[2].path).write_bytes(b"changed")
    assert client.post(creative.ENDPOINT, json=payload).status_code == 422


def test_flux_variants_reuse_only_identical_verified_components(tmp_path, monkeypatch):
    from dataclasses import replace
    from studio_server import catalog, model_download

    base = catalog.load()
    old, new = [base.get(f"flux-2-klein-4b-{quant}-drawthings") for quant in ("q8p", "q6p")]
    assert old.files[1:] == new.files[1:]
    assert old.files[0].sha256 != new.files[0].sha256
    assert old.files[2].sha256 == "48369d4b1495aec3df0579591f4bf9c199a73cc288130df2359c4a173c5ae864"

    def tiny(e):
        return replace(e, files=tuple(replace(p, size=len(p.path), sha256=hashlib.sha256(p.path.encode()).hexdigest())
                                      for p in e.files))

    old, new = tiny(old), tiny(new)
    dirs = model_download.Dirs(tmp_path, tmp_path / "engine")
    dirs.install_dir(old).mkdir()
    for part in old.files:
        dirs.target(old, part).write_bytes(part.path.encode())
    # Same size and a stale verification record must never pass the second SHA check.
    dirs.target(old, old.files[2]).write_bytes(b"X" * old.files[2].size)
    verified = []
    installer = model_download.Installer(replace(base, entries=(old, new)), dirs, verified=lambda *_: True,
                                         on_verified=lambda p, h: verified.append((p.name, h)))

    def fetch(part, target, *args):
        target.parent.mkdir(exist_ok=True)
        target.with_name(target.name + ".part").write_bytes(part.path.encode())
        return part.sha256

    monkeypatch.setattr(installer.fetcher, "fetch", fetch)
    assert installer.install(new) == [new.files[0].path, new.files[2].path]
    assert verified == [(p.path, p.sha256) for p in new.files]
    assert not dirs.target(new, new.files[1]).samefile(dirs.target(old, old.files[1]))
    for part in new.files:
        assert dirs.target(new, part).read_bytes() == part.path.encode()


@pytest.mark.parametrize("refused", [None, engine.TURBO_MODEL, engine.TEXT_ENCODER, engine.AUTOENCODER])
def test_a_style_starts_only_with_an_approved_image_model(client, monkeypatch, refused):
    from studio_server import enterprise

    monkeypatch.setattr(creative.platform_support, "IS_MACOS", True)
    studio = client.app.state.studio
    folder = studio.engine.models_dir
    data = engine.SQLITE_MAGIC + b"style"
    (folder / "style.ckpt").write_bytes(data)
    item = dict(name="test", file="style.ckpt", kind="lora", license="test", sha256=hashlib.sha256(data).hexdigest())
    (folder / "studio-creative.json").write_text(json.dumps([item]))
    started = []

    async def render(argv, folder, output, *_):
        started.append(argv)
        Image.linear_gradient("L").convert("RGB").resize((1024, 1024)).save(output)
        return 1, output

    def verify(path):  # in Enterprise it also writes integrity_refused
        if path.name == refused:
            raise PermissionError("not approved")

    monkeypatch.setattr(studio.engine, "_run", render)
    monkeypatch.setattr(enterprise, "verify_component", verify)
    answer = client.post(creative.ENDPOINT, json=dict(name="test", prompt="Cloud", license="test", sha256=item["sha256"], consent=True))
    if refused:
        assert answer.status_code == 409 and answer.json()["detail"] == "not approved" and not started
    else:
        assert answer.status_code == 200 and len(started) == 1


def test_a_list_written_by_hand_is_no_approval(tmp_path, monkeypatch):
    data = engine.SQLITE_MAGIC + b"video"
    (tmp_path / "wan_v2.2_5b_ti2v_q8p.ckpt").write_bytes(data)
    (tmp_path / "studio-creative.json").write_text(json.dumps([dict(
        name="own", file="wan_v2.2_5b_ti2v_q8p.ckpt", kind="video", license="x", sha256=hashlib.sha256(data).hexdigest())]))
    assert len(creative.checkpoints(tmp_path)) == 1
    monkeypatch.setattr(creative.enterprise, "managed", lambda: True)
    assert creative.checkpoints(tmp_path) == []
