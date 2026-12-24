"""The coordinator of the modes on Windows and Linux: `studio_modes.py` with a simulated system module.

The window is a small Python program. Nothing here needs a second operating system, a volume or an administrator.
"""

import contextlib
import json
import os
import runpy
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SYSTEMS = {"linux": ".gocryptfs", "win32": ".vhdx"}


@pytest.fixture(params=SYSTEMS)
def pc(request, tmp_path, monkeypatch):
    """`studio_modes.py` as on the system, with a backend that only takes notes."""
    root = tmp_path / "root"
    suffix = SYSTEMS[request.param]
    fake = ModuleType("backend")
    fake.log, fake.idle, fake.screen, fake.busy, fake.open, fake.key = [], None, None, False, False, False

    @contextlib.contextmanager
    def lock(path):
        if fake.busy:
            raise BlockingIOError
        yield

    def secure_folder(path):
        path.mkdir(parents=True, exist_ok=True)
        return path

    def detach(image, force=False):
        fake.log.append(("detach", force))
        fake.open = False
        return True

    @contextlib.contextmanager
    def guardian(image, lock_file):
        fake.log.append("guarded")
        yield lambda: fake.log.append("sent away")

    for name, value in dict(
        root=lambda: root, vault=lambda: root / f"Workspace{suffix}", policy_path=lambda: tmp_path / "policy.json",
        BACKUP_SUFFIX=suffix, own_password=False, trusted=lambda path: path.exists(), lock=lock, secure_folder=secure_folder,
        prepare=lambda mode: fake.log.append(("prepare", mode)), command=lambda app, mode: [sys.executable, str(app), mode],
        popen_options=dict, session_id=lambda process: process.pid, stop_leftovers=lambda *a: fake.log.append(("leftovers", *a)),
        environment=lambda mode, home, tmp: {"FROM_BACKEND": mode, **({"SYSTEMROOT": os.environ["SYSTEMROOT"]} if os.name == "nt" else {})},
        kill=lambda process: (fake.log.append("kill"), process.kill()), message=lambda text: fake.log.append(("message", text)),
        mounted=lambda image: ("device", root / "mount") if fake.open else None, detach=detach, created=lambda path: path.stat().st_mtime,
        to_trash=lambda path: path.rename(tmp_path / f"trash-{path.name}"), authorize=lambda: True, locked=lambda: fake.screen,
        idle_seconds=lambda: fake.idle, copy=shutil.copytree, valid=lambda path: (path / "valid").is_file(),
        fingerprint=lambda path: "".join(f.read_text() for f in sorted(path.iterdir())),
        restore=lambda image, source: fake.log.append(("restore", source)), guardian=guardian, keepers=lambda image: [7] if fake.key else [],
    ).items():
        setattr(fake, name, value)
    window = tmp_path / "window.py"
    monkeypatch.setitem(sys.modules, "modes_windows" if request.param == "win32" else "modes_linux", fake)
    monkeypatch.setenv("CLOUDFREE_APP_BINARY", str(window))
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "home"))
    names = runpy.run_path(str(SCRIPTS / "studio_modes.py"), init_globals={"simulated_system": request.param})
    names = names["main"].__globals__  # what the functions really see
    monkeypatch.setitem(names, "WATCH", 0.05)
    monkeypatch.setattr(names["watch"], "__defaults__", (0.05, time.time))
    return SimpleNamespace(names=names, fake=fake, window=window, tmp=tmp_path, root=root, system=request.param,
                           home=tmp_path / "home", policy=tmp_path / "policy.json", Problem=names["Problem"])


def test_the_backend_shares_one_failure_class(pc):
    assert pc.fake.Problem is pc.Problem


def test_the_window_gets_a_clean_environment(pc, monkeypatch):
    out = pc.tmp / "seen.json"
    pc.window.write_text(f"import json,os,sys\njson.dump([sys.argv[1], dict(os.environ)], open({str(out)!r}, 'w'))\nprint('switch:offline')\n")
    monkeypatch.setenv("STUDIO_STATIC_DIR", "/evil")
    monkeypatch.setenv("SECRET_TOKEN", "x")
    monkeypatch.setenv("STUDIO_POLICY", "{}")
    monkeypatch.setenv("STUDIO_POLICY_CHECKED", "1")
    monkeypatch.setenv("STUDIO_BROKER_TOKEN", "x")
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.setenv("STUDIO_MODELS_DIR", str(pc.tmp / "models"))
    for mode, config in (("standard", {}), ("offline", {}), ("enterprise", {"max_threads": 3, "backup": True})):
        pc.home.mkdir(exist_ok=True)
        pc.policy.unlink(missing_ok=True)
        if config:
            pc.policy.write_text(json.dumps(config))
        assert pc.names["launch"](mode, config, pc.home) == "offline"
        given, env = json.loads(out.read_text())
        assert given == env["STUDIO_MODE"] == env["FROM_BACKEND"] == mode
        assert env["STUDIO_UNIFIED"] == "1" and env["STUDIO_PINNED"] == "0" and env["STUDIO_HOME"] == str(pc.home)
        # Standard is as without modes; the others start from nothing
        assert {"SECRET_TOKEN", "STUDIO_STATIC_DIR"} & set(env) == ({"SECRET_TOKEN", "STUDIO_STATIC_DIR"} if mode == "standard" else set())
        assert not {"STUDIO_POLICY_CHECKED", "STUDIO_BROKER_TOKEN"} & set(env) and ("STUDIO_POLICY" in env) == (mode == "enterprise")
        assert ("STUDIO_MODELS_DIR" in env) == (mode != "enterprise")
        assert ("HF_HUB_OFFLINE" in env) == (mode != "standard")
        assert Path(env["TMPDIR"]).resolve().is_relative_to(pc.home.resolve()) == (mode != "standard")
        assert not Path(env["TMPDIR"]).exists()  # gone with the window
        assert ("prepare", mode) in pc.fake.log or mode == "standard"
    assert env["OMP_NUM_THREADS"] == "3" and json.loads(env["STUDIO_POLICY"]) == config and "STUDIO_BROKER" not in env


@pytest.mark.parametrize("code,key", [(5, "crashed"), (78, None)])
def test_the_end_of_the_window(pc, code, key):
    pc.window.write_text(f"raise SystemExit({code})")
    key = key or {"linux": "namespace", "win32": "appcontainer"}[pc.system]
    with pytest.raises(pc.Problem) as caught:
        pc.names["launch"]("offline", {}, pc.home)
    assert caught.value.key == key
    assert any(entry[0] == "leftovers" for entry in pc.fake.log)


def test_nothing_starts_if_the_lock_is_not_possible(pc):
    def refuse(mode):
        raise pc.Problem("namespace")

    pc.fake.prepare = refuse
    pc.window.write_text(f"open({str(pc.tmp / 'ran')!r}, 'w')")
    with pytest.raises(pc.Problem, match="namespace"):
        pc.names["launch"]("offline", {}, pc.home)
    assert not (pc.tmp / "ran").exists()


LISTENS = "import sys\nfor line in sys.stdin:\n    print('switch:' + line.strip(), flush=True)\n    break\n"


@pytest.mark.parametrize("cause", ["screen", "idle", "policy", "damaged"])
def test_the_window_hears_that_it_must_lock(pc, cause):
    pc.window.write_text(LISTENS)
    config = {"idle_minutes": 1}
    pc.policy.write_text(json.dumps(config))
    if cause == "screen":
        pc.fake.screen = True
    if cause == "idle":
        pc.fake.idle = 95
    if cause in ("policy", "damaged"):
        text = "{" if cause == "damaged" else '{"idle_minutes": 2}'
        threading.Timer(0.3, pc.policy.write_text, (text,)).start()
    assert pc.names["launch"]("enterprise", config, pc.home) == ("policy" if cause in ("policy", "damaged") else "lock")


def test_only_a_pinning_policy_ends_the_other_modes(pc):
    pc.window.write_text(LISTENS.replace("import sys\n", "import sys, threading, os\nthreading.Timer(1, lambda: os._exit(0)).start()\n"))
    pc.fake.screen, pc.fake.idle = True, 9999
    pc.policy.write_text('{"idle_minutes": 1}')  # appeared after the start, but does not concern this mode
    assert pc.names["launch"]("offline", {}, pc.home) is None
    pc.policy.write_text('{"force_enterprise": true}')
    assert pc.names["launch"]("offline", {}, pc.home) == "policy"


def test_sleep_locks_and_a_deaf_window_is_ended(pc, monkeypatch):
    clock = iter([0, 1, 60, 61, 90])
    ui = SimpleNamespace(stdin=SimpleNamespace(write=lambda order: orders.append(order), flush=lambda: None))
    orders, told = [], []
    pc.fake.kill = lambda process: orders.append("killed")
    pc.names["watch"](ui, "enterprise", {}, threading.Event(), told, 0.001, lambda: next(clock))
    assert orders == [b"lock\n", "killed"] and told == ["lock"]


def test_a_window_that_has_to_be_ended_still_counts_as_locked(pc, monkeypatch):
    monkeypatch.setitem(pc.names, "NUDGE", 0.2)
    pc.window.write_text("import time\ntime.sleep(60)\n")  # hears nothing
    pc.policy.write_text("{}")
    pc.fake.screen = True
    assert pc.names["launch"]("enterprise", {}, pc.home) == "lock" and "kill" in pc.fake.log


def test_the_key_program_is_ended_even_if_the_folder_is_already_gone(pc):
    pc.fake.open, calls = True, []

    def detach(image, force=False):
        calls.append(force)
        pc.fake.open = False
        return force

    pc.fake.detach = detach
    pc.names["close_volume"](pc.fake.vault())
    assert calls == [False, True]


# ---- main()


@pytest.fixture
def run(pc, monkeypatch):
    """main() with fake dialogs; `plan` = what each run of the window asks for."""
    pc.window.touch()
    pc.started, pc.asked, pc.answers, pc.plan = [], [], {}, []

    def ask(kind, *details, timeout=None):
        pc.asked.append((kind, *details))
        return pc.answers.get(kind)

    def launch(mode, config, home):
        pc.started.append(mode)
        return pc.plan.pop(0) if pc.plan else None

    def attach(image, password):
        if not image.exists():
            image.mkdir()
            (image / "valid").write_text("encrypted")
        pc.fake.open = True
        return pc.root / "mount"

    pc.fake.attach = attach
    pc.answers["create"] = pc.answers["unlock"] = "a passphrase that is long"
    monkeypatch.setitem(pc.names, "ask", ask)
    monkeypatch.setitem(pc.names, "launch", launch)

    def go(*plan):
        pc.plan[:] = plan
        pc.names["main"]()
        return pc.started

    return go


def test_the_whole_way_through_the_modes(pc, run):
    assert run("offline", "enterprise", "lock", "standard") == ["standard", "offline", "enterprise", "enterprise", "standard"]
    assert not pc.fake.open and (pc.root / "mode").read_text() == "standard"
    assert [kind for kind, *_ in pc.asked] == ["create", "unlock"]


def test_a_refused_administrator_keeps_enterprise(pc, run):
    pc.fake.authorize = lambda: False
    assert run("enterprise", "standard") == ["standard", "enterprise", "enterprise"]


def test_a_lock_that_is_not_possible_goes_back_and_says_so(pc, run, monkeypatch):
    def launch(mode, config, home):
        pc.started.append(mode)
        if mode == "offline":
            raise pc.Problem("namespace", "why")
        return pc.plan.pop(0) if pc.plan else None

    monkeypatch.setitem(pc.names, "launch", launch)
    assert run("offline") == ["standard", "offline", "standard"]
    assert ("notice", "namespace", "why") in pc.asked


@pytest.mark.parametrize("answer", ["standard", None])
def test_a_saved_mode_that_became_impossible_asks_instead_of_a_dead_end(pc, run, answer):
    def prepare(mode):
        raise pc.Problem("namespace", mode)

    pc.fake.prepare = prepare
    for mode, question in (("offline", "choose"), ("enterprise", "leave")):
        pc.root.mkdir(exist_ok=True)
        (pc.root / "mode").write_text(mode)
        pc.answers[question] = answer
        pc.asked.clear()
        pc.started.clear()
        assert run() == ([answer] if answer else [])
        assert [entry[:2] for entry in pc.asked] == [("notice", "namespace"), (question,)]
    assert not pc.fake.vault().exists()  # nobody was asked for a passphrase


def test_the_end_of_the_login_session_closes_the_workspace(pc, run, monkeypatch):
    limits = []
    close = pc.names["close_volume"]
    monkeypatch.setitem(pc.names, "close_volume", lambda image, limit=0: (limits.append(limit), close(image, limit)))

    def launch(mode, config, home):
        signal.raise_signal(signal.SIGTERM)
        raise AssertionError("not reached")

    monkeypatch.setitem(pc.names, "launch", launch)
    pc.root.mkdir(exist_ok=True)
    (pc.root / "mode").write_text("enterprise")
    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(SystemExit):
        run()
    assert not pc.fake.open and limits == [0, pc.names["FORCE_LOCKED"]] and signal.getsignal(signal.SIGTERM) is before
    assert pc.fake.log.index("guarded") < pc.fake.log.index(("detach", False))


SIGNALS = [getattr(signal, name) for name in ("SIGTERM", "SIGHUP", "SIGINT") if hasattr(signal, name)]


@pytest.fixture
def enterprise(pc, run, monkeypatch):
    monkeypatch.setitem(pc.names, "launch", lambda *_: pc.names["stop_leftovers"](None, "window") or "lock")
    pc.root.mkdir(exist_ok=True)
    (pc.root / "mode").write_text("enterprise")
    return run


@pytest.mark.parametrize("number", SIGNALS)
def test_a_signal_does_not_stop_the_closing(pc, enterprise, number):
    detach = pc.fake.detach

    def interrupted(image, force=False):
        signal.raise_signal(number)
        return detach(image, force)

    pc.fake.detach = interrupted
    with pytest.raises(SystemExit) as caught:
        enterprise()
    assert caught.value.code == 128 + number and not pc.fake.open


@pytest.mark.parametrize("number", SIGNALS)
def test_a_signal_during_the_question_closes_by_force(pc, enterprise, monkeypatch, number):
    """Nobody may be there to answer any more."""
    detach, ask = pc.fake.detach, pc.names["ask"]
    pc.fake.detach = lambda image, force=False: force and detach(image, force)
    monkeypatch.setattr(pc.names["time"], "sleep", lambda _: None)
    monkeypatch.setitem(pc.names, "launch", lambda *_: "standard")  # the person is there: no limit
    monkeypatch.setitem(pc.names, "ask", lambda kind, *a, **k: signal.raise_signal(number) if kind == "volume" else ask(kind, *a, **k))
    with pytest.raises(SystemExit):
        enterprise()
    assert not pc.fake.open and pc.fake.log[-1] == ("detach", True)


def test_a_signal_while_the_workspace_opens(pc, enterprise, monkeypatch):
    unlock = pc.names["unlock"]
    monkeypatch.setitem(pc.names, "unlock", lambda image: (unlock(image), signal.raise_signal(signal.SIGTERM)))
    with pytest.raises(SystemExit):
        enterprise()
    assert not pc.fake.open and pc.fake.log.index("guarded") < pc.fake.log.index(("detach", False))


def test_the_guardian_goes_only_if_the_workspace_is_closed_or_the_person_wants_it_open(pc, enterprise, monkeypatch):
    ask = pc.names["ask"]
    pc.fake.detach = lambda image, force=False: False
    monkeypatch.setattr(pc.names["time"], "sleep", lambda _: None)
    monkeypatch.setitem(pc.names, "launch", lambda *_: "standard")

    def broken(kind, *a, **k):
        if kind == "volume":
            raise RuntimeError("dialog")
        return ask(kind, *a, **k)

    monkeypatch.setitem(pc.names, "ask", broken)
    with pytest.raises(RuntimeError):
        enterprise()
    assert pc.fake.open and "guarded" in pc.fake.log and "sent away" not in pc.fake.log
    pc.fake.open = False
    monkeypatch.setitem(pc.names, "ask", lambda kind, *a, **k: None if kind == "volume" else ask(kind, *a, **k))
    with pytest.raises(pc.Problem, match="volume"):
        enterprise()
    assert pc.fake.open and pc.fake.log[-1] == "sent away"


def test_a_failed_task_does_not_stop_the_way_to_force(pc, monkeypatch):
    detach = pc.fake.detach

    def failing(image, force=False):
        if not force:
            raise pc.Problem("volume", "task")
        return detach(image, force)

    pc.fake.detach, pc.fake.open = failing, True
    monkeypatch.setitem(pc.names, "ask", lambda kind, *a, **k: "force")
    pc.names["close_volume"](pc.fake.vault())
    assert not pc.fake.open


def test_a_program_with_the_key_is_ended_even_if_nothing_is_mounted(pc, run):
    pc.fake.key = True
    pc.names["close_volume"](pc.fake.vault())
    assert pc.fake.log == [("detach", True)]


def test_a_workspace_left_open_is_closed_before_anything_can_fail(pc, run):
    pc.fake.open = True
    pc.policy.write_text("{")
    with pytest.raises(pc.Problem):
        run()
    assert not pc.fake.open


def test_a_workspace_without_a_date_is_a_case_for_a_backup(pc, run):
    def created(path):
        raise FileNotFoundError(path)

    pc.fake.created = created
    pc.policy.write_text('{"retention_days": 30, "force_enterprise": true}')
    pc.fake.vault().mkdir(parents=True)
    (pc.fake.vault() / "valid").write_text("x")
    assert run() == ["enterprise"]
    with pytest.raises(pc.Problem) as caught:
        pc.names["restore"](pc.fake.vault(), pc.fake.vault(), 30)
    assert caught.value.key == "backup_invalid"


def test_a_pinned_computer_never_opens_another_mode(pc, run):
    pc.policy.write_text('{"force_enterprise": true}')
    assert run("standard") == ["enterprise", "enterprise"]
    assert ("notice", "pinned") in [entry[:2] for entry in pc.asked]
    pc.started.clear()
    pc.answers["create"] = pc.answers["unlock"] = None
    assert run() == []


def test_a_damaged_policy_starts_nothing(pc, run):
    for text, key in (("{", "policy_json"), ('{"nope": 1}', "policy_unknown"), ('{"backup": true, "backup": false}', "policy_unknown")):
        pc.policy.write_text(text)
        with pytest.raises(pc.Problem) as caught:
            run()
        assert not pc.started and (caught.value.key == key or key == "policy_unknown" and caught.value.key.startswith("policy_"))


def test_backup_and_restore(pc, run):
    pc.policy.write_text('{"backup": true}')
    drive = pc.tmp / "drive"
    drive.mkdir()
    pc.answers["folder"] = str(drive)
    run("enterprise", "backup")
    copy, = drive.glob("Cloudfree-Enterprise-*" + SYSTEMS[pc.system])
    assert (copy / "valid").read_text() == "encrypted" and copy.with_suffix(".sha256").is_file()
    pc.answers["archive"] = str(copy)
    workspace = pc.fake.vault()
    (workspace / "valid").write_text("newer")
    pc.started.clear()
    run("restore")
    if pc.system == "win32":
        assert ("restore", copy) in pc.fake.log and (workspace / "valid").read_text() == "newer"  # its own script does it
    else:
        assert (workspace / "valid").read_text() == "encrypted"
        assert [f.joinpath("valid").read_text() for f in pc.root.glob("Replaced-*")] == ["newer"]
    (copy / "valid").write_text("changed")
    pc.names["copies"]("restore", workspace, 0)
    assert pc.asked[-1][:2] == ("notice", "backup_changed")


def test_the_system_may_ask_for_the_passphrase_itself(pc):
    pc.fake.own_password, pc.fake.attach = True, lambda image, password: None
    assert pc.names["unlock"](pc.fake.vault()) is None

    def damaged(image, password):
        raise subprocess.CalledProcessError(1, ["x"], stderr=b"lock: Locked")

    pc.fake.attach = damaged
    with pytest.raises(pc.Problem) as caught:
        pc.names["unlock"](pc.fake.vault())
    assert (caught.value.key, caught.value.detail) == ("damaged", "lock: Locked")


def test_a_second_start_brings_the_window_to_the_front(pc, run, monkeypatch):
    pc.fake.busy, calls = True, []
    monkeypatch.setattr(subprocess, "run", lambda command, env, **_: calls.append((command, env["CLOUDFREE_FOCUS"])))
    assert run() == [] and calls == [([str(pc.window)], "1")]


def test_an_expired_workspace_goes_to_the_trash(pc, run):
    pc.policy.write_text('{"retention_days": 30}')
    workspace = pc.fake.vault()
    workspace.mkdir(parents=True)
    (workspace / "old").write_text("x")
    os.utime(workspace, (1, time.time() - 86400 * 40))
    run()
    assert (pc.tmp / f"trash-{workspace.name}" / "old").exists() and not (workspace / "old").exists()
    assert ("notice", "expired", 30) in pc.asked


def test_a_rule_this_system_cannot_follow_stops_the_start(pc, run):
    pc.policy.write_text('{"force_enterprise": true, "biometrics": true}')
    with pytest.raises(pc.Problem, match="biometrics"):
        run()
    assert not pc.started and not pc.fake.open
