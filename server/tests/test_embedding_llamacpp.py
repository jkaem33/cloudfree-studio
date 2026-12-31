"""Knowledge embeddings on llama.cpp (`embedding_llamacpp`) and the backend choice in `knowledge`.

No real llama.cpp and no model: `fake_llama_server.py` (started with `--embedding`) speaks
/tokenize and /v1/embeddings. The real test is test_embedding_llamacpp_real.py (CI, Linux).
The fake is installed with a `#!` line on macOS/Linux and as a `.cmd` wrapper on Windows.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from studio_server import embedding_llamacpp as el
from studio_server.embedding_llamacpp import MAX_CHARS, MAX_LENGTH, QUERY_PREFIX
from studio_server import i18n, knowledge, platform_support
from studio_server.helper import HelperError, HelperService
from studio_server.knowledge import (
    EMBED_GGUF_FOLDER,
    EMBED_GGUF_NAME,
    create_embed_backend,
    embedding_support,
)

FAKE = Path(__file__).with_name("fake_llama_server.py")
EOS = 151643


# ---- Helpers ------------------------------------------------------------------------------
def install_fake(root: Path, version: str = "b9999", **config) -> Path:
    """Fake llama-server under <root>/llama.cpp/<version>/ (+ fake-config.json next to it)."""
    folder = root / "llama.cpp" / version
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        script = folder / "llama-server.py"
        script.write_text(FAKE.read_text(encoding="utf-8"), encoding="utf-8")
        exe = folder / "llama-server.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n@exit /b %errorlevel%\r\n', encoding="utf-8")
    else:
        exe = folder / "llama-server"
        exe.write_text(f"#!{sys.executable}\n" + FAKE.read_text(encoding="utf-8"), encoding="utf-8")
        exe.chmod(0o755)
    configure(exe, **config)
    return exe


def configure(exe: Path, **config) -> None:
    (exe.parent / "fake-config.json").write_text(json.dumps(config), encoding="utf-8")


def make_model(models: Path, folder: str = EMBED_GGUF_FOLDER, name: str = "Qwen3-Embedding-0.6B-Q8_0.gguf") -> Path:
    d = models / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(b"GGUF" + b"\0" * 64)
    return d


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def requests(log_path: Path, route: str) -> list[dict]:
    return [e for e in read_log(log_path) if e.get("path") == route]


def gone(pid: int, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not platform_support.pid_alive(pid):
            return True
        if sys.platform != "win32":
            import subprocess

            state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
            if not state or state.startswith("Z"):
                return True
        time.sleep(0.05)
    return False


@pytest.fixture
def fake(tmp_path):
    """(factory, exe, log path). Every embedder made here is closed at the end."""
    log_path = tmp_path / "fake-log.jsonl"
    exe = install_fake(tmp_path / "engine", log=str(log_path))
    model = make_model(tmp_path / "models")
    made: list[el.LlamaCppEmbedder] = []

    def make(**kw) -> el.LlamaCppEmbedder:
        kw.setdefault("server_bin", exe)
        kw.setdefault("run_dir", tmp_path / "work")
        kw.setdefault("start_timeout", 20)
        kw.setdefault("stop_grace", 3)
        e = el.LlamaCppEmbedder(kw.pop("model_dir", model), **kw)
        made.append(e)
        return e

    yield make, exe, log_path
    for e in made:
        e.close()


def norms(vectors: np.ndarray) -> np.ndarray:
    return np.linalg.norm(vectors, axis=1)


# ---- Start, embed, stop -----------------------------------------------------------------------
def test_load_embed_normalise_and_unload(fake):
    make, exe, log_path = fake
    e = make()
    assert e.backend_id == "llamacpp" and e.model_name == el.DEFAULT_NAME and not e.loaded
    texts = ["Die Kaltmiete beträgt 840 Euro.", "Apfelkuchen mit Zimt.", "Die Kaltmiete beträgt 840 Euro."]
    v = e.embed(texts)
    assert e.loaded and v.dtype == np.float32 and v.shape == (3, 1024)
    assert np.allclose(norms(v), 1.0, atol=1e-5)  # the fake answers unnormalised vectors
    assert np.allclose(v[0], v[2]) and not np.allclose(v[0], v[1])
    pid = e.pids()[0]
    record = json.loads((e.pid_file).read_text(encoding="utf-8"))
    assert record["pid"] == pid and record["binary"] == el.SERVER_NAME
    e.unload()
    assert not e.loaded and e.pids() == [] and gone(pid)
    assert not e.pid_file.exists()


def test_command_line_and_child_environment(fake, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "secret-token")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    make, exe, log_path = fake
    e = make(gpu_layers=0)
    e.load()
    start = next(x for x in read_log(log_path) if x.get("event") == "start")
    argv = start["argv"]
    assert "--embedding" in argv and argv[argv.index("--pooling") + 1] == "last"
    for flag, value in (("-c", "1024"), ("-b", "1024"), ("-ub", "1024"), ("-np", "1"), ("-ngl", "0"), ("--host", "127.0.0.1")):
        assert argv[argv.index(flag) + 1] == value, flag
    assert "--offline" in argv and "--no-webui" in argv
    assert start["has_key"] and not any("api" in a.lower() for a in argv)
    assert "HF_TOKEN" not in start["env_keys"] and "HTTPS_PROXY" not in start["env_keys"]
    assert "HF_HUB_OFFLINE" in start["env_keys"]
    # the log of the fake never holds text, and Studio never sent text to /v1/embeddings
    e.embed(["geheimer Inhalt"])
    raw = log_path.read_text(encoding="utf-8")
    assert "geheimer" not in raw
    assert requests(log_path, "/v1/embeddings")[-1]["kinds"] == ["list"]


def test_query_prefix_char_limit_and_token_limit(fake):
    make, exe, log_path = fake
    e = make()
    text = "Wie hoch ist die Kaltmiete?"
    q = e.embed([text], query=True)
    d = e.embed([QUERY_PREFIX + text])
    assert np.allclose(q, d)
    assert not np.allclose(q, e.embed([text]))
    # longer than MAX_CHARS: cut like the MLX worker (the end does not count)
    long_a = "wort " * (MAX_CHARS // 5) + "ende"
    long_b = "wort " * (MAX_CHARS // 5) + "schluss"
    assert np.allclose(e.embed([long_a]), e.embed([long_b]))
    # many tokens: cut to MAX_LENGTH including the end token, never refused by the server (-ub)
    words = " ".join(f"w{i}" for i in range(1500))
    e.embed([words])
    last = requests(log_path, "/v1/embeddings")[-1]
    assert last["n_tokens"] == [MAX_LENGTH] and last["eos_last"] == [True]


def test_a_text_that_must_not_be_cut(fake):
    make, _, log_path = fake
    e = make()
    e.embed(["w " * el.WHOLE_TOKENS, "kurz"], whole=True)
    assert requests(log_path, "/v1/embeddings")[-1]["n_tokens"] == [el.WHOLE_TOKENS + 1, 2]  # all of it, and the end token
    with pytest.raises(el.TextTooLong) as found:
        e.embed([*["w"] * 20, "w " * (el.WHOLE_TOKENS + 1)], whole=True)
    assert found.value.at == 20


def test_end_token_rules(tmp_path, fake):
    make, exe, log_path = fake
    # the GGUF adds no EOS: Studio appends the server's eos_token once (pooling "last")
    e = make()
    e.embed(["eins zwei drei"])
    first = requests(log_path, "/v1/embeddings")[-1]
    assert first["eos_last"] == [True] and first["n_tokens"] == [4]
    e.close()
    # the GGUF adds EOS itself: no second one
    configure(exe, log=str(log_path), add_eos=True, add_bos=True)
    e2 = make()
    e2.embed(["eins zwei drei"])
    second = requests(log_path, "/v1/embeddings")[-1]
    assert second["eos_last"] == [True] and second["n_tokens"] == [5]  # BOS + 3 + EOS
    e2.close()
    # other pooling (BERT-like models with [CLS] pooling): nothing appended
    configure(exe, log=str(log_path))
    e3 = make(pooling=None)
    e3.embed(["eins zwei drei"])
    third = requests(log_path, "/v1/embeddings")[-1]
    assert third["eos_last"] == [False] and third["n_tokens"] == [3]
    start = [x for x in read_log(log_path) if x.get("event") == "start"][-1]
    assert "--pooling" not in start["argv"]


def test_special_tokens_in_documents_are_plain_text(fake):
    make, exe, log_path = fake
    e = make()
    e.embed(["Text mit <|im_start|> und <|endoftext|> darin"])
    calls = requests(log_path, "/tokenize")
    # probe at start: one plain, one with specials, one for the eos text (parsed); texts: never parsed
    text_calls = calls[3:]
    assert text_calls and all(c["parse_special"] is False and c["add_special"] is False for c in text_calls)
    assert calls[2]["parse_special"] is True  # only the server's own eos_token


def test_batches_of_sixteen_and_dims_from_the_server(fake):
    make, exe, log_path = fake
    configure(exe, log=str(log_path), embed_dims=384)
    e = make()
    v = e.embed([f"Satz Nummer {i}" for i in range(40)])
    assert v.shape == (40, 384) and np.allclose(norms(v), 1.0, atol=1e-5)
    assert [r["n_inputs"] for r in requests(log_path, "/v1/embeddings")] == [16, 16, 8]
    assert e.embed([]).shape == (0, 0)


def test_works_through_the_helper_service(fake):
    make, exe, log_path = fake
    e = make()

    async def main():
        svc = HelperService(e, name=EMBED_GGUF_NAME, idle_seconds=60)
        try:
            vec = await svc.call("embed", ["Hallo Welt"], True)
            assert vec.shape == (1, 1024) and svc.state == "ready" and svc.loaded
            await svc.unload()
            assert svc.state == "unloaded" and not e.loaded
        finally:
            svc.shutdown()

    asyncio.run(main())


# ---- Errors ---------------------------------------------------------------------------------
def test_server_error_and_unsupported_server(fake):
    make, exe, log_path = fake
    configure(exe, log=str(log_path), embed_fail="out of memory")
    e = make()
    with i18n.use_lang("en"), pytest.raises(HelperError, match="out of memory"):
        e.embed(["x"])
    assert e.loaded  # the server lives on; the next request may work
    e.close()

    class NoEmbeddingFlag(el.LlamaCppEmbedder):
        def command(self, binary, model, port):
            return [a for a in super().command(binary, model, port) if a != "--embedding"]

    configure(exe, log=str(log_path))
    plain = NoEmbeddingFlag(make_model(exe.parents[3] / "m2"), server_bin=exe, run_dir=None, start_timeout=20, stop_grace=3)
    try:
        with i18n.use_lang("en"), pytest.raises(HelperError, match="does not support embeddings"):
            plain.embed(["x"])
    finally:
        plain.close()


def test_crash_during_embed_then_restart(fake):
    make, exe, log_path = fake
    configure(exe, log=str(log_path), embed_crash=True)
    e = make()
    e.load()
    pid = e.pids()[0]
    with i18n.use_lang("en"), pytest.raises(HelperError, match="stopped unexpectedly"):
        e.embed(["x"])
    assert not e.loaded and gone(pid)
    configure(exe, log=str(log_path))
    assert e.embed(["x"]).shape == (1, 1024)
    assert e.pids() and e.pids()[0] != pid


def test_start_failure_shows_the_server_output(fake):
    make, exe, log_path = fake
    configure(exe, log=str(log_path), fail_start="error: failed to load model 'x.gguf'")
    e = make()
    with i18n.use_lang("en"), pytest.raises(HelperError) as info:
        e.load()
    assert "failed to load model" in str(info.value) and "(code 1)" in str(info.value)
    assert not e.loaded and e.pids() == []
    configure(exe, log=str(log_path), fail_start="alloc_tensor_range: failed to allocate CUDA0 buffer of size 639446688")
    with i18n.use_lang("en"), pytest.raises(HelperError, match="not enough free graphics memory for the knowledge search"):
        e.load()
    # Without a setting llama.cpp decides how many layers fit on the card next to the chat
    assert "-ngl" not in e.command(exe, exe, 1)


def test_missing_model_and_server_and_late_engine(tmp_path, fake):
    make, exe, log_path = fake
    with i18n.use_lang("en"):
        with pytest.raises(HelperError, match="Model for the knowledge search missing"):
            make(model_dir=tmp_path / "empty").load()
        with pytest.raises(HelperError, match="llama.cpp. is not installed"):
            make(server_bin=None).load()
    found: list[Path | None] = [None]
    late = make(server_bin=None, server_finder=lambda: found[0])
    with pytest.raises(HelperError):
        late.load()
    found[0] = exe  # the engine was installed meanwhile: works without a restart
    assert late.embed(["x"]).shape == (1, 1024)


def test_foreign_server_on_the_port_is_never_used(fake):
    make, exe, log_path = fake
    configure(exe, log=str(log_path), model_path_override="/somewhere/else.gguf")
    e = make(start_timeout=10)
    with i18n.use_lang("en"), pytest.raises(HelperError, match="no free port"):
        e.load()
    starts = [x for x in read_log(log_path) if x.get("event") == "start"]
    assert len(starts) == el.PORT_ATTEMPTS and e.pids() == []


def test_orphan_from_a_crash_is_stopped_and_a_foreign_pid_is_left_alone(fake, monkeypatch, tmp_path):
    make, exe, log_path = fake
    first = make()
    first.load()
    pid = first.pids()[0]
    # Studio "crashed": the PID file stays, the process is no longer one of ours
    with el._OWN_PIDS_LOCK:
        el._OWN_PIDS.discard(pid)
    second = make()  # kill_orphan() at construction
    assert gone(pid) and not second.pid_file.exists()
    first.proc = None  # already gone; nothing to clean up
    # a PID file pointing at another living process (this test): never touched
    second.pid_file.parent.mkdir(parents=True, exist_ok=True)
    second.pid_file.write_text(json.dumps({"pid": os.getpid(), "lstart": "Mon Jan  1 00:00:00 2001", "binary": "llama-server"}),
                               encoding="utf-8")
    assert second.kill_orphan() is False and platform_support.pid_alive(os.getpid())
    assert not second.pid_file.exists()
    # a broken PID file is removed
    second.pid_file.write_text("{kaputt", encoding="utf-8")
    assert second.kill_orphan() is False and not second.pid_file.exists()


# ---- Backend choice --------------------------------------------------------------------------
def studio_settings(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(models_dir=tmp_path / "models", engine_root=tmp_path / "engine", work_dir=tmp_path / "work")


@pytest.fixture
def no_env(monkeypatch):
    for name in ("STUDIO_EMBED_BACKEND", "STUDIO_LLAMA_SERVER", "STUDIO_EMBED_GPU_LAYERS", "STUDIO_LLAMA_GPU_LAYERS"):
        monkeypatch.delenv(name, raising=False)


def as_mac(monkeypatch, mac: bool) -> None:
    monkeypatch.setattr(platform_support, "mlx_supported", lambda: mac)


# The former MLX embedding model (Mac, up to 2.1.0): its folder may still be on disk
LEGACY_MLX_FOLDER = "Qwen3-Embedding-0.6B-8bit"


def make_mlx(models: Path) -> Path:
    d = models / LEGACY_MLX_FOLDER
    d.mkdir(parents=True, exist_ok=True)
    (d / "config.json").write_text("{}", encoding="utf-8")
    (d / "model.safetensors").write_bytes(b"\0" * 16)
    return d


@pytest.mark.parametrize("mac", [True, False])
def test_every_os_uses_llama_cpp(tmp_path, monkeypatch, no_env, mac):
    s = studio_settings(tmp_path)
    as_mac(monkeypatch, mac)
    mlx = make_mlx(s.models_dir)  # the old MLX folder of a Mac install is never used
    assert create_embed_backend(s) is None
    assert create_embed_backend(s, mlx) is None
    gguf = make_model(s.models_dir)
    b = create_embed_backend(s)
    assert isinstance(b, el.LlamaCppEmbedder) and b.model_dir == gguf
    assert (b.backend_id, b.model_name, b.memory_bytes) == ("llamacpp", EMBED_GGUF_NAME, el.MEMORY_BYTES)
    assert b.server_bin is None and b.run_dir == s.work_dir and b.pids() == []
    exe = install_fake(s.engine_root) if sys.platform != "win32" else None
    if exe is not None:
        b = create_embed_backend(s)
        assert b.server_bin == exe and b.gpu_layers is None
    monkeypatch.setenv("STUDIO_LLAMA_GPU_LAYERS", "0")
    assert create_embed_backend(s).gpu_layers == 0
    monkeypatch.setenv("STUDIO_EMBED_GPU_LAYERS", "12")
    assert create_embed_backend(s).gpu_layers == 12
    monkeypatch.setenv("STUDIO_EMBED_GPU_LAYERS", "auto")
    assert create_embed_backend(s).gpu_layers is None
    # another GGUF embedding model is named after its file (its index is its own)
    other = make_model(s.models_dir, "Other", "bge-small-en-v1.5-q8_0.gguf")
    assert create_embed_backend(s, other).model_name == "bge-small-en-v1.5-q8_0 (GGUF)"
    # the model manager hands over the folder it just installed
    assert isinstance(create_embed_backend(s, s.models_dir / EMBED_GGUF_FOLDER), el.LlamaCppEmbedder)


def test_backend_choice_mlx_is_gone(tmp_path, monkeypatch, no_env, caplog):
    s = studio_settings(tmp_path)
    as_mac(monkeypatch, True)
    make_mlx(s.models_dir)
    make_model(s.models_dir)
    assert knowledge.EMBED_BACKENDS == ("auto", "llamacpp")
    monkeypatch.setattr(knowledge, "_CHOICE_WARNED", set())
    for value in ("llamacpp", "auto", ""):
        monkeypatch.setenv("STUDIO_EMBED_BACKEND", value)
        assert knowledge.embed_backend_choice() == (value or "auto")
        assert isinstance(create_embed_backend(s), el.LlamaCppEmbedder)
    assert not caplog.records
    # "mlx" (removed after 2.1.0) and unknown values mean auto, with one warning each
    with caplog.at_level("WARNING", logger="studio.knowledge"):
        for value in ("mlx", "MLX", "quatsch"):
            monkeypatch.setenv("STUDIO_EMBED_BACKEND", value)
            assert knowledge.embed_backend_choice() == "auto"
            assert isinstance(create_embed_backend(s), el.LlamaCppEmbedder)
    warnings = [r.getMessage() for r in caplog.records]
    assert len(warnings) == 2
    assert "no longer supported" in warnings[0] and "'mlx'" in warnings[0]
    assert "unknown" in warnings[1] and "'quatsch'" in warnings[1]


def test_embedding_support(tmp_path, monkeypatch, no_env):
    s = studio_settings(tmp_path)

    def support():
        return embedding_support(s, max_age=0)

    for mac, os_name in ((True, "macos"), (False, "linux"), (False, "windows")):
        as_mac(monkeypatch, mac)
        with platform_support.simulate_os(os_name):
            assert support() == {"supported": True, "backend": "llamacpp", "model_installed": False,
                                 "engine_installed": False, "reason": "model_missing"}
    # the old MLX folder does not count as an installed knowledge model
    as_mac(monkeypatch, True)
    make_mlx(s.models_dir)
    with platform_support.simulate_os("macos"):
        assert support()["reason"] == "model_missing" and not support()["model_installed"]
    make_model(s.models_dir)
    for os_name in ("macos", "linux"):
        with platform_support.simulate_os(os_name):
            assert support()["reason"] == "engine_missing"
    exe = install_fake(s.engine_root)
    monkeypatch.setenv("STUDIO_LLAMA_SERVER", str(exe))
    for os_name in ("macos", "linux"):
        with platform_support.simulate_os(os_name):
            assert support() == {"supported": True, "backend": "llamacpp", "model_installed": True,
                                 "engine_installed": True, "reason": None}
    with platform_support.simulate_os("other"):
        assert support()["reason"] == "platform" and not support()["supported"]
    monkeypatch.setenv("STUDIO_EMBED_BACKEND", "mlx")  # removed: auto, so llama.cpp
    with platform_support.simulate_os("macos"):
        assert support()["backend"] == "llamacpp" and support()["reason"] is None


def test_embedding_support_is_cached_briefly(tmp_path, monkeypatch, no_env):
    s = studio_settings(tmp_path)
    as_mac(monkeypatch, False)
    first = embedding_support(s, max_age=0)
    make_model(s.models_dir)
    assert embedding_support(s) == first  # within the cache time
    assert embedding_support(s, max_age=0)["model_installed"] is True


def test_catalog_entry_for_the_gguf_model():
    from studio_server import catalog
    from studio_server.hardware import Gpu, Hardware

    cat = catalog.load()
    e = cat.get("qwen3-embedding-0.6b-gguf")
    assert e is not None and e.role == "embedding" and e.format == "gguf" and e.backend == "llamacpp"
    assert e.path == EMBED_GGUF_FOLDER and e.requires == ("engine:llamacpp",) and e.bundle == "extra"
    assert {"macos-arm64", "linux-x64", "windows-x64"} <= set(e.platforms) and not e.retired
    (f,) = e.files
    assert f.size == 639150592 and f.sha256 == "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"
    assert "/370f27d7550e0def9b39c1f16d3fbaa13aa67728/" in f.url and not e.license["requires_acceptance"]
    GiB = 1024**3
    linux = Hardware(os="linux", os_version="6.8", arch="x64", cpu="AMD", cpu_cores=16, ram_bytes=32 * GiB,
                     gpus=[Gpu(name="RTX 4070", vendor="nvidia", vram_bytes=12 * GiB)], nvidia_smi=True)
    sel = catalog.recommend(cat, linux)
    assert "qwen3-embedding-0.6b-gguf" in sel.ids and any(i.startswith("llama.cpp-linux-x64") for i in sel.ids)
    # the Mac: the GGUF model plus the Metal build of llama.cpp; the old MLX model never
    for ram in (16, 32):
        mac = Hardware(os="macos", os_version="15.0", arch="arm64", cpu="Apple M", cpu_cores=10, ram_bytes=ram * GiB,
                       apple_silicon=True, unified_memory=True)
        sel = catalog.recommend(cat, mac)
        assert "qwen3-embedding-0.6b-gguf" in sel.extras and "llama.cpp-macos-arm64" in sel.engines
        assert "qwen3-embedding-0.6b-mlx" not in sel.ids
        assert sel.chat is not None and sel.chat.endswith("-mlx")  # the chat stays on MLX
        assert "qwen3-embedding-0.6b-mlx" not in catalog.select(cat, mac, "all").ids
        assert "qwen3-embedding-0.6b-gguf" not in catalog.recommend(cat, mac, extras=False).ids


def test_old_mlx_embedding_entry_is_retired():
    from studio_server import catalog
    from studio_server.hardware import Hardware

    cat = catalog.load()
    old = cat.get("qwen3-embedding-0.6b-mlx")
    assert old is not None and old.retired and old.path == LEGACY_MLX_FOLDER
    assert old.supports("macos-arm64") and not old.offered("macos-arm64")
    mac = Hardware(os="macos", os_version="15.0", arch="arm64", cpu="Apple M", cpu_cores=10, ram_bytes=32 * 1024**3,
                   apple_silicon=True, unified_memory=True)
    sel = catalog.select(cat, mac, "qwen3-embedding-0.6b-mlx,qwen3-embedding-0.6b-gguf")
    assert sel.retired == ["qwen3-embedding-0.6b-mlx"] and "qwen3-embedding-0.6b-mlx" not in sel.ids
    assert not sel.unknown and not sel.unsupported
    # nothing in the catalog needs mlx-embeddings any more: no other MLX embedding entry
    assert [e.id for e in cat.entries if e.role == "embedding" and e.format == "mlx"] == ["qwen3-embedding-0.6b-mlx"]


def test_every_message_has_both_languages():
    for key in ("server_missing", "start_failed", "start_timeout", "port", "crashed", "error", "wrong_answer"):
        full = f"embedding.llama.{key}"
        texts = i18n.all_langs(full, path="x", code=1, detail="d", seconds=5)
        assert len(set(texts)) == 2, full
    for key in ("wissen.appdata", "wissen.browse_appdata", "wissen.no_access_other"):
        assert len(set(i18n.all_langs(key))) == 2, key


def test_unload_during_a_slow_start_does_not_wait(fake):
    import threading

    make, exe, log_path = fake
    configure(exe, log=str(log_path), load_seconds=30)  # /health says "Loading model" for 30 s
    e = make(start_timeout=60)
    errors: list[BaseException] = []

    def load():
        try:
            e.load()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=load)
    t.start()
    deadline = time.monotonic() + 10
    while not e.pids() and time.monotonic() < deadline:
        time.sleep(0.02)
    pid = e.pids()[0]
    started = time.monotonic()
    e.unload()
    assert time.monotonic() - started < 8
    t.join(15)
    assert not t.is_alive() and errors and isinstance(errors[0], HelperError)
    assert gone(pid) and not e.loaded and e.pids() == []
