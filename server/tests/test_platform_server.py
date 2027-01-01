"""The server on Windows/Linux (simulated) and the 2.0 platform plumbing in A's modules.

- every studio_server module imports with mlx blocked, and the app starts and answers
  /api/status with sys.platform set to linux or win32 (in a subprocess);
- POST /api/app/shutdown, the `features` report, dictation without a model off the Mac;
- the Windows/Linux branches of operations, llm_llamacpp, netwatch, memory_usage,
  hardware, diagnostics and storage.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from studio_server import platform_support as ps

SERVER_DIR = Path(__file__).resolve().parents[1]

# Runs in a fresh interpreter: block mlx*, import third-party packages with the real
# platform, then pretend to be another OS while importing and starting Studio.
SIMULATED_START = r'''
import importlib, importlib.abc, json, os, pkgutil, sys

class BlockMlx(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name == "mlx" or name.startswith(("mlx.", "mlx_")):
            raise ImportError("blocked for the test: " + name)
        return None

sys.meta_path.insert(0, BlockMlx())
import fastapi, uvicorn, httpx, starlette, pydantic, numpy, PIL, sse_starlette, pypdf  # noqa: E401,F401
from fastapi.testclient import TestClient

target, home = sys.argv[1], sys.argv[2]
if target == "win32":
    # Parts of the stdlib (shutil.which) call Windows APIs when sys.platform says win32
    import shutil
    shutil.which = lambda *a, **k: None
sys.platform = target
import studio_server
for info in pkgutil.iter_modules(studio_server.__path__):
    if info.name != "__main__":
        importlib.import_module("studio_server." + info.name)
assert not any(m == "mlx" or m.startswith(("mlx.", "mlx_")) for m in sys.modules), "mlx was imported"
from studio_server import platform_support as ps
from studio_server.app import create_app
from studio_server.config import load_settings

from pathlib import Path
settings = load_settings(home=Path(home), host="127.0.0.1", port=8881, static_dir=Path(home) / "static")
app = create_app(settings, start_workers=False, shutdown_token="t" * 40)
with TestClient(app, base_url="http://localhost:8881", client=("127.0.0.1", 50000)) as client:
    status = client.get("/api/status").json()
    dictation = client.post("/api/diktat", content=b"RIFF").status_code
    forbidden = client.post("/api/app/shutdown").status_code
print(json.dumps({"os": ps.OS, "features": status["features"], "llm_backend": status["llm"]["backend"],
                  "awake": status["betrieb"]["awake"], "dictation": dictation, "forbidden": forbidden}))
'''


@pytest.mark.parametrize("target,os_name", [("linux", "linux"), ("win32", "windows")])
def test_server_imports_and_starts_without_mlx(tmp_path, target, os_name):
    env = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_")}
    env["STUDIO_HOME"] = str(tmp_path / "home")
    env["PYTHONUTF8"] = "1"
    out = subprocess.run(
        [sys.executable, "-c", SIMULATED_START, target, str(tmp_path / "home")],
        capture_output=True, text=True, timeout=180, cwd=str(SERVER_DIR), env=env, check=False,
    )
    assert out.returncode == 0, out.stderr[-4000:]
    data = json.loads(out.stdout.strip().splitlines()[-1])
    assert data["os"] == os_name
    f = data["features"]
    assert f["platform"]["os"] == os_name and f["platform"]["apple_silicon"] is False
    assert f["platform"]["key"] == f"{os_name}-{f['platform']['arch']}"
    assert f["chat"]["supported"] is True and f["chat"]["backend"] == "llamacpp" and data["llm_backend"] == "llamacpp"
    for name in ("dictation", "helper", "describe"):
        assert f[name] == {**f[name], "supported": True, "available": False, "reason": "model_missing"}
        assert f[name]["detail"]
    assert f["knowledge"]["available"] is False
    assert f["images"]["available"] is False and f["images"]["reason"] is not None
    assert set(f["upscale"]["factors"]) == {"2", "4"}
    assert data["dictation"] == 409 and data["forbidden"] == 403
    assert data["awake"]["method"] == ("windows" if os_name == "windows" else data["awake"]["method"])


# ---- Shutdown route --------------------------------------------------------------------
def _client(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000),
                      headers={"X-Cloudfree-Lang": "en"})


def test_shutdown_route_absent_without_token(make_app):
    with _client(make_app()) as client:
        r = client.post("/api/app/shutdown", headers={"X-Studio-Shutdown-Token": "x" * 40})
        assert r.status_code == 404


def test_shutdown_route_checks_token_and_stops(make_app):
    token = "s3cret-" + "k" * 40
    called: list[str] = []
    ps.set_shutdown_handler(lambda: called.append("stop"))
    try:
        with _client(make_app(shutdown_token=token)) as client:
            assert client.post("/api/app/shutdown").status_code == 403
            r = client.post("/api/app/shutdown", headers={"X-Studio-Shutdown-Token": token[:-1] + "x"})
            assert r.status_code == 403 and "Cloudfree Studio app" in r.json()["detail"]
            assert called == []
            # A foreign web page cannot trigger it either (Origin check of LocalOnlyMiddleware)
            r = client.post("/api/app/shutdown", headers={"X-Studio-Shutdown-Token": token,
                                                          "Origin": "http://evil.example"})
            assert r.status_code == 403 and called == []
            r = client.post("/api/app/shutdown", headers={"X-Studio-Shutdown-Token": token})
            assert r.status_code == 202 and r.json() == {"stopping": True}
            assert called == ["stop"]
    finally:
        ps.set_shutdown_handler(None)


def test_main_wires_token_and_handler(monkeypatch):
    """__init__.main passes the token to create_app and sets the uvicorn handler."""
    import inspect

    import studio_server

    src = inspect.getsource(studio_server.main)
    assert "take_shutdown_token()" in src and "create_app(settings, shutdown_token=shutdown_token)" in src
    assert 'setattr(server, "should_exit", True)' in src and "ensure_utf8_stdio()" in src


# ---- Feature report on this computer -------------------------------------------------------
def test_features_shape_on_the_test_app(make_app):
    with _client(make_app()) as client:
        f = client.get("/api/status").json()["features"]
    assert set(f) == {"platform", "chat", "images", "upscale", "knowledge", "dictation", "helper", "describe"}
    assert f["platform"]["os"] == ps.os_name() and f["platform"]["apple_silicon"] == ps.mlx_supported()
    reasons = {None, "platform", "engine_missing", "model_missing", "license", "not_ready", "hardware", "not_approved"}
    for name, value in f.items():
        if name == "platform":
            continue
        assert {"supported", "available", "reason", "detail"} <= set(value), name
        assert value["reason"] in reasons and isinstance(value["available"], bool)
    assert set(f["images"]) >= {"engine", "model", "img2img", "edit", "inpaint", "references"}
    assert set(f["upscale"]["factors"]) == {"2", "4"}
    # The fake engine is ready: images work, with every Draw Things capability
    assert f["images"]["available"] is True and f["images"]["reason"] is None
    assert f["images"]["edit"] and f["images"]["inpaint"] and f["images"]["references"]
    if ps.mlx_supported():
        # Mac: dictation/helper/describe exist, only the models are missing in the test home
        for name in ("dictation", "helper", "describe"):
            assert f[name]["supported"] is True and f[name]["reason"] == "model_missing"


def test_features_follow_the_engine_status(make_app, fake_engine):
    app = make_app()
    studio = app.state.studio
    from studio_server.engine import EngineStatus

    studio.jobs.set_engine_status(EngineStatus(ready=False, detail="Engine fehlt", problems={"_engine": "fehlt"}))
    f = studio.features_view()
    assert f["images"]["available"] is False and f["images"]["detail"] == "Engine fehlt"
    assert f["images"]["reason"] in ("engine_missing", "not_ready")
    assert f["upscale"]["available"] is False and f["upscale"]["factors"] == {"2": False, "4": False}

    class Caps:
        id = "sdcpp"

        def capabilities(self, status=None):
            return {"supported": False, "reason": "platform", "model": None, "img2img": False, "edit": False,
                    "inpaint": False, "references": False, "upscale": {"2": False, "4": False}}

    studio.engine = Caps()  # type: ignore[assignment]
    f = studio.features_view()
    assert f["images"]["supported"] is False and f["images"]["reason"] == "platform" and f["images"]["detail"]
    assert f["images"]["engine"] == "sdcpp" and f["images"]["edit"] is False


def test_features_on_simulated_linux(make_app, monkeypatch):
    app = make_app(helper_backend=None, diktat_backend=None, seher_backend=None, embed_backend=None)
    studio = app.state.studio
    with ps.simulate_os("linux"):
        f = studio.features_view()
    assert f["platform"]["os"] == "linux" and f["platform"]["apple_silicon"] is False
    details = [f[name]["detail"] for name in ("dictation", "helper", "describe")]
    for name in ("dictation", "helper", "describe"):
        assert f[name] == {**f[name], "supported": True, "available": False, "reason": "model_missing"}
    assert "Whisper Small" in details[0] and all("Qwen3.5 4B (GGUF)" in d for d in details[1:])
    assert f["knowledge"]["available"] is False
    with ps.simulate_os("other"):
        f = studio.features_view()
    assert all(f[name]["reason"] == "platform" for name in ("dictation", "helper", "describe"))


def test_dictation_without_a_model_is_409(make_app, monkeypatch):
    with _client(make_app(diktat_backend=None)) as client:
        for runtime, text in (("cpu", "Dictation needs a Whisper model"), (None, "Not available on this computer")):
            monkeypatch.setattr(ps, "small_model_runtime", lambda value=runtime: value)
            r = client.post("/api/diktat", content=b"RIFF....")
            assert r.status_code == 409 and text in r.json()["detail"]


def test_mlx_services_are_not_built_off_the_mac(settings, monkeypatch, fake_llm, fake_engine):
    from conftest import quiet_betrieb
    from studio_server import app as app_module
    from studio_server.operations import KeepAwake

    for name in ("Qwen3.5-4B-MLX-4bit", "whisper-large-v3-turbo"):
        (settings.models_dir / name).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ps, "mlx_supported", lambda: False)
    app = app_module.create_app(settings, llm_backend=fake_llm, engine=fake_engine.make(settings.arbeit_dir),
                                betrieb=quiet_betrieb(settings.home), keep_awake=KeepAwake(enabled=False))
    studio = app.state.studio
    assert studio.helper.backend is None and studio.diktat.backend is None and studio.seher.backend is None


def test_mlx_backend_refuses_off_the_mac(tmp_path, monkeypatch):
    from studio_server.llm import MlxBackend

    monkeypatch.setattr(ps, "mlx_supported", lambda: False)
    backend = MlxBackend(tmp_path)
    with pytest.raises(RuntimeError, match="Apple silicon|Apple-Chip"):
        backend.load()
    backend.unload()  # nothing loaded: no mlx import


# ---- operations ------------------------------------------------------------------------------
def test_operations_read_power_memory_dispatch(monkeypatch):
    from studio_server import operations

    monkeypatch.setattr(ps, "read_power", lambda: {"source": "akku", "percent": 9, "charging": False,
                                                    "has_battery": True})
    monkeypatch.setattr(ps, "read_memory", lambda: {"available": 1, "total": 2, "pressure": "normal",
                                                     "swap_used": 0})
    with ps.simulate_os("linux"):
        assert operations.read_power()["percent"] == 9
        assert operations.read_memory()["total"] == 2
    with ps.simulate_os("windows"):
        assert operations.read_power()["source"] == "akku"


def test_engine_check_lock_on_windows_uses_pid_alive(tmp_path, monkeypatch):
    from studio_server import operations

    lock = tmp_path / ".pruefung.lock"
    lock.write_text("4321\n")
    monkeypatch.setattr(os, "kill", lambda *_a: (_ for _ in ()).throw(AssertionError("no os.kill on Windows")))
    monkeypatch.setattr(ps, "pid_alive", lambda pid: pid == 4321)
    with ps.simulate_os("windows"):
        assert operations.read_engine_check_lock(lock) == 4321
        lock.write_text("4322\n")
        assert operations.read_engine_check_lock(lock) is None


def test_keep_awake_uses_platform_handles(monkeypatch):
    from studio_server.operations import KeepAwake

    released: list[str] = []

    class Handle:
        def __init__(self):
            self.on = True

        def poll(self):
            return None if self.on else 0

        def release(self):
            self.on = False
            released.append("x")

        def active(self):
            return self.on

    made: list[tuple[int, str]] = []

    def fake_for_pid(pid, reason):
        made.append((pid, reason))
        return Handle()

    monkeypatch.setattr(ps, "keep_awake_for_pid", fake_for_pid)
    with ps.simulate_os("windows"):
        ka = KeepAwake()
        assert ka.enabled and ka.method == "windows"
        with ka.hold("chat"):
            assert ka.view() == {"available": True, "active": ["chat"], "method": "windows"}
        assert ka.view()["active"] == [] and released == ["x"]
        handle = ka.for_pid(77, "bild")
        assert ka.active() == ["bild"]
        ka.stop_all()
        assert ka.active() == [] and not handle.active()
        assert made == [(os.getpid(), "chat"), (77, "bild")]
        assert KeepAwake(enabled=False).enabled is False
    with ps.simulate_os("linux"):
        monkeypatch.setattr(ps, "keep_awake_method", lambda: None)
        ka = KeepAwake()
        assert ka.enabled is False and ka.view()["method"] is None and ka.for_pid(1) is None


def test_keep_awake_on_this_mac_is_unchanged():
    from studio_server.operations import CAFFEINATE, KeepAwake

    if not ps.IS_MACOS:
        pytest.skip("macOS only")
    ka = KeepAwake()
    assert ka.method == "caffeinate" and ka.enabled == CAFFEINATE.is_file()
    assert KeepAwake(binary=None).enabled is False


def test_memory_gate_uses_the_engines_value():
    from studio_server.operations import GB, Betrieb

    b = Betrieb(home=Path("."), memory_reader=lambda: {"available": 6 * GB, "total": 16 * GB, "pressure": "normal",
                                                       "swap_used": 0})
    assert b.memory_gate("entwurf") is not None  # table: 10 GB
    assert b.memory_gate("entwurf", 4 * GB) is None
    assert b.memory_gate("entwurf", 8 * GB)[0] == "speicher"


# ---- llama.cpp on Windows/Linux --------------------------------------------------------------
def test_llamacpp_child_env_windows_path(tmp_path, monkeypatch):
    from studio_server import llm_llamacpp

    version = tmp_path / "engine" / "llama.cpp" / "b13368"
    version.mkdir(parents=True)
    exe = version / "llama-server.exe"
    exe.write_text("")
    (version / "cudart64_12.dll").write_text("")
    monkeypatch.setenv("PATH", "systemdir")
    monkeypatch.setenv("HF_TOKEN", "secret")
    with ps.simulate_os("windows"):
        env = llm_llamacpp.child_env(exe, "key")
    parts = env["PATH"].split(os.pathsep)
    assert parts[0] == str(version) and parts[-1] == "systemdir"
    assert env["LLAMA_API_KEY"] == "key" and "HF_TOKEN" not in env and env["HF_HUB_OFFLINE"] == "1"


def test_llamacpp_cuda_runtime_sibling_on_linux(tmp_path, monkeypatch):
    from studio_server import llm_llamacpp

    version = tmp_path / "engine" / "llama.cpp" / "b13368"
    build = version / "llama-b13368"
    cudart = version / "cudart-llama-b13368-bin-ubuntu-cuda-12.8-x64"
    build.mkdir(parents=True)
    cudart.mkdir()
    (cudart / "libcudart.so.12").write_text("")
    (version / "other").mkdir()
    exe = build / "llama-server"
    exe.write_text("")
    with ps.simulate_os("linux"):
        assert llm_llamacpp._cuda_runtime_dirs(exe) == [cudart]
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/lib")
        env = llm_llamacpp.child_env(exe, "k")
    assert env["LD_LIBRARY_PATH"].split(os.pathsep) == [str(build), str(cudart), "/opt/lib"]
    with ps.simulate_os("macos"):
        assert llm_llamacpp._cuda_runtime_dirs(exe) == []


def test_llamacpp_windows_process_helpers(tmp_path, monkeypatch):
    from studio_server import llm_llamacpp

    monkeypatch.setattr(ps, "pid_alive", lambda pid: pid == 900)
    monkeypatch.setattr(ps, "process_identity", lambda pid: {"lstart": "1339", "comm": r"C:\e\llama-server.exe"})
    stopped: list[tuple[int, float]] = []
    monkeypatch.setattr(ps, "terminate_tree", lambda p, grace, kill_wait=2.0, **kw: stopped.append((p, grace)) or True)
    with ps.simulate_os("windows"):
        assert llm_llamacpp._alive_pid(900) and not llm_llamacpp._alive_pid(901)
        assert llm_llamacpp._ps(900, "lstart") == "1339"
        backend = llm_llamacpp.LlamaCppBackend(tmp_path / "m.gguf", server_bin=None, run_dir=tmp_path)
        backend.pid_file.write_text(json.dumps({"pid": 900, "lstart": "1339", "binary": "llama-server.exe"}))
        assert backend.kill_orphan() is True and stopped == [(900, backend.stop_grace)]
        assert not backend.pid_file.exists()
        # Reused PID (other start time): never stopped
        backend.pid_file.write_text(json.dumps({"pid": 900, "lstart": "1", "binary": "llama-server.exe"}))
        assert backend.kill_orphan() is False and len(stopped) == 1
        # _terminate goes through terminate_tree, never signals
        proc = SimpleNamespace(pid=5, poll=lambda: None)
        llm_llamacpp._terminate(proc, grace=1.0)  # type: ignore[arg-type]
        assert stopped[-1] == (proc, 1.0)


def test_llm_backends_apple_silicon_matches(monkeypatch):
    from studio_server import llm_backends

    assert llm_backends.apple_silicon() == ps.apple_silicon()
    with ps.simulate_os("windows"):
        assert llm_backends.apple_silicon() is False
        assert llm_backends.choose_backend(Path("/nowhere"), override="") == "llamacpp"


# ---- netwatch, memory_usage, hardware, diagnostics, storage ------------------------------------
NETSTAT = """
Aktive Verbindungen

  Proto  Lokale Adresse         Remoteadresse          Status           PID
  TCP    0.0.0.0:135            0.0.0.0:0              ABHÖREN          1124
  TCP    127.0.0.1:8790         0.0.0.0:0              ABHÖREN          500
  TCP    127.0.0.1:8790         127.0.0.1:50001        HERGESTELLT      500
  TCP    10.0.0.5:50000         140.82.112.3:443       HERGESTELLT      501
  TCP    [::]:8790              [::]:0                 ABHÖREN          500
  TCP    [::1]:8790             [::1]:50002            HERGESTELLT      500
  UDP    0.0.0.0:5353           *:*                                     500
  UDP    127.0.0.1:5000         *:*                                     501
"""


def test_parse_netstat_and_classify():
    from studio_server.netwatch import classify, parse_netstat

    sockets = parse_netstat(NETSTAT, {500, 501})
    assert all(s.pid in (500, 501) for s in sockets) and len(sockets) == 7
    findings = {(f.kind, f.address) for f in classify(sockets)}
    assert findings == {("verbindung", "140.82.112.3:443"), ("offen", "[::]:8790"), ("offen", "0.0.0.0:5353")}
    assert parse_netstat("garbage\nTCP x\n") == []


def test_netwatch_method_per_os(monkeypatch):
    from studio_server import netwatch

    monkeypatch.setattr(netwatch, "netstat_available", lambda: True)
    with ps.simulate_os("windows"):
        nw = netwatch.NetWatch(holder_kind=lambda: None, engine_pid_file=lambda: None)
        assert nw.sampler is netwatch.netstat_sampler and nw.view()["method"] == "netstat"
        assert netwatch._group_members(123) == [123]
    monkeypatch.setattr(netwatch, "lsof_available", lambda: False)
    with ps.simulate_os("linux"):
        nw = netwatch.NetWatch(holder_kind=lambda: None, engine_pid_file=lambda: None)
        assert nw.available is False and nw.view()["state"] == "nicht_verfuegbar" and nw.view()["method"] is None


def test_memory_usage_per_os(tmp_path, monkeypatch):
    from studio_server import memory_usage

    proc = tmp_path / "proc" / "42"
    proc.mkdir(parents=True)
    (proc / "smaps_rollup").write_text("Rss:  2048 kB\nPss:  1024 kB\n")
    assert memory_usage.parse_proc_kb((proc / "smaps_rollup").read_text(), "Pss") == 1024 * 1024
    assert memory_usage._linux_bytes(42, tmp_path / "proc") == 1024 * 1024
    (proc / "smaps_rollup").unlink()
    (proc / "status").write_text("Name: x\nVmRSS:\t   512 kB\n")
    assert memory_usage._linux_bytes(42, tmp_path / "proc") == 512 * 1024
    assert memory_usage._linux_bytes(43, tmp_path / "proc") is None
    monkeypatch.setattr(ps, "process_private_bytes", lambda pid: 777 if pid == 9 else None)
    with ps.simulate_os("windows"):
        assert memory_usage.footprint(9) == 777 and memory_usage.footprint(10) is None
    if ps.IS_MACOS:
        assert memory_usage.footprint(os.getpid())  # libproc, as before


def test_hardware_windows_helpers():
    from studio_server import hardware

    assert hardware.windows_version("10.0.22631") == "11 (22631)"
    assert hardware.windows_version("10.0.19045") == "10 (19045)"
    assert hardware.windows_version("weird") == "weird"
    gpus = hardware.parse_windows_gpus(json.dumps([
        {"Name": "AMD Radeon RX 7800 XT", "AdapterRAM": 4293918720, "DriverVersion": "31.0"},
        {"Name": "Intel(R) UHD Graphics 770", "AdapterRAM": 1073741824, "DriverVersion": "32.0"},
    ]))
    assert gpus[0].vram_bytes is None
    hardware.apply_registry_vram(gpus, {"AMD Radeon RX 7800 XT": 16 * hardware.GiB, "Other": 1})
    assert gpus[0].vram_bytes == 16 * hardware.GiB and gpus[1].vram_bytes == hardware.GiB
    hw = hardware.Hardware(os="windows", os_version="11", arch="x64", cpu="x", cpu_cores=8, ram_bytes=1,
                           gpus=[hardware.Gpu(name="RTX 4070", vendor="nvidia", driver="572.16"),
                                 hardware.Gpu(name="RTX 3060", vendor="nvidia", driver="566.36")])
    assert hardware.nvidia_driver_major(hw) == 572
    hw.gpus = []
    assert hardware.nvidia_driver_major(hw) == 0
    if sys.platform != "win32":
        assert hardware._registry_vram() == {}


def test_diagnostics_os_release():
    from studio_server.diagnostics import os_release

    assert os_release('NAME="Ubuntu"\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\n') == "Ubuntu 24.04.1 LTS"
    assert os_release("NAME=Fedora\nVERSION_ID=41\n") == "Fedora 41"
    assert os_release("") is None


def test_storage_replace_retries_on_windows(tmp_path, monkeypatch):
    from studio_server import storage

    src = tmp_path / "a.tmp"
    dst = tmp_path / "a.json"
    src.write_text("1")
    real = os.replace
    fails = {"n": 2}

    def flaky(a, b):
        if fails["n"]:
            fails["n"] -= 1
            raise PermissionError(13, "in use")
        real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    monkeypatch.setattr(storage, "REPLACE_RETRY_SECONDS", 0)
    with ps.simulate_os("windows"):
        storage.replace(src, dst)
    assert dst.read_text() == "1"
    fails["n"] = 1
    src.write_text("2")
    with ps.simulate_os("linux"), pytest.raises(PermissionError):
        storage.replace(src, dst)  # POSIX: no retry (as before)
    fails["n"] = 10
    with ps.simulate_os("windows"), pytest.raises(PermissionError):
        storage.replace(src, dst)
    monkeypatch.setattr(os, "replace", real)
    storage.write_json(tmp_path / "w.json", {"ok": True})
    assert json.loads((tmp_path / "w.json").read_text()) == {"ok": True}


def test_python_m_studio_server_entry_point():
    main = SERVER_DIR / "src" / "studio_server" / "__main__.py"
    text = main.read_text(encoding="utf-8")
    assert "from . import main" in text and 'if __name__ == "__main__":' in text


def test_nvidia_driver_major_from_windows_driver_version():
    """Without nvidia-smi, Win32_VideoController gives "32.0.15.6636" (= NVIDIA 566.36)."""
    from studio_server.hardware import _driver_major

    assert _driver_major("32.0.15.6636") == 566
    assert _driver_major("32.0.15.7283") == 572
    assert _driver_major("31.0.15.5222") == 552
    assert _driver_major("566.36") == 566
    assert _driver_major("550.54.15") == 550  # Linux nvidia-smi
    assert _driver_major(None) is None and _driver_major("") is None


def test_knowledge_not_available_while_llama_cpp_is_missing():
    """GGUF embedding model installed, llama.cpp not: the backend object exists, but it cannot run."""
    from types import SimpleNamespace

    from studio_server.app import Studio

    fake = SimpleNamespace(
        einbettung=SimpleNamespace(available=True, backend=SimpleNamespace(backend_id="llamacpp")),
        _embedding_support_cached=lambda: {"supported": True, "backend": "llamacpp", "reason": "engine_missing"},
    )
    f = Studio._knowledge_feature(fake, mlx=False)
    assert f["available"] is False and f["reason"] == "engine_missing" and f["detail"]
    fake._embedding_support_cached = lambda: {"supported": True, "backend": "llamacpp", "reason": None}
    f = Studio._knowledge_feature(fake, mlx=False)
    assert f["available"] is True and f["reason"] is None
