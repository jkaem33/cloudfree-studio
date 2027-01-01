"""Operations: caffeinate, battery, memory, disk space, render later, worker restart,
chat quarantine, partial answers, export, diagnostics, log file and engine update."""

from __future__ import annotations

import io
import json
import logging
import os
import socket
import sys
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio_server import engine_check
from studio_server.operations import (
    GB,
    KeepAwake,
    available_bytes,
    parse_pmset,
    parse_swap,
    parse_vm_stat,
)
from studio_server.config import load_settings
from studio_server.engine import (
    ENGINE_SHA256,
    ENGINE_VERSION,
    DrawThingsEngine,
    installed_versions,
    resolve_engine,
)
from studio_server.logs import ErrorRing, RedactFilter, redact, setup_logging

from conftest import AC_POWER, FAKE_ENGINE, quiet_betrieb, read_sse, wait_for, mode_is, posix_only

JOB = {"prompt": "a lighthouse at dusk", "preset": "entwurf", "width": 1216, "height": 896}
BATTERY = {"source": "akku", "percent": 50, "charging": False, "has_battery": True}


def open_client(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


class Power:
    """Mutable battery state for tests."""

    def __init__(self, **state):
        self.state = {**AC_POWER, **state}

    def __call__(self):
        return dict(self.state)


# ---- Parser -------------------------------------------------------------------------
def test_parse_pmset_ac_battery_and_desktop():
    ac = parse_pmset(
        "Now drawing from 'AC Power'\n -InternalBattery-0 (id=36175971)\t80%; AC attached; not charging present: true\n"
    )
    assert ac == {"source": "netzteil", "percent": 80, "charging": False, "has_battery": True}
    batt = parse_pmset(
        "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t17%; discharging; 1:12 remaining present: true\n"
    )
    assert batt["source"] == "akku" and batt["percent"] == 17 and batt["charging"] is False
    charging = parse_pmset("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t55%; charging; 0:40 remaining\n")
    assert charging["charging"] is True
    desktop = parse_pmset("Now drawing from 'AC Power'\n")
    assert desktop == {"source": "netzteil", "percent": None, "charging": None, "has_battery": False}
    assert parse_pmset(None)["source"] is None


def test_parse_vm_stat_and_swap():
    text = (
        "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
        "Pages free:                                  1000.\n"
        "Pages active:                                 500.\n"
        "Pages inactive:                               200.\n"
        "Pages speculative:                             50.\n"
        "Pages purgeable:                               10.\n"
        '"Translation faults":                     1697636538.\n'
    )
    pages = parse_vm_stat(text)
    assert pages["page_size"] == 16384 and pages["pages free"] == 1000
    assert available_bytes(pages) == (1000 + 200 + 50 + 10) * 16384
    assert available_bytes({}) is None
    swap = parse_swap("total = 3072.00M  used = 1967.44M  free = 1104.56M  (encrypted)")
    assert swap["total"] == 3072 * 1024**2 and swap["used"] == int(1967.44 * 1024**2)
    assert parse_swap("") is None


# ---- Rules -----------------------------------------------------------------------
def test_battery_pause_with_hysteresis(tmp_path):
    power = Power(**BATTERY)
    b = quiet_betrieb(tmp_path, power_reader=power)
    b.refresh()
    assert b.queue_gate() is None
    power.state["percent"] = 19
    assert b.refresh() is True
    kind, text = b.queue_gate()
    assert kind == "akku" and "19 %" in text
    power.state["percent"] = 22  # between 20 and 25: stays paused
    b.refresh()
    assert b.queue_gate() is not None
    power.state["percent"] = 25
    b.refresh()
    assert b.queue_gate() is None
    power.state.update(percent=10, source="netzteil")  # never paused on the power supply
    b.refresh()
    assert b.queue_gate() is None


def test_disk_gate(tmp_path):
    b = quiet_betrieb(tmp_path, disk_reader=lambda _p: {"free": 1e9, "total": 100e9})  # disks count in decimal GB
    b.refresh()
    kind, text = b.queue_gate()
    assert kind == "platz" and "1,0 GB frei" in text and "2,0 GB" in text
    b.disk_reader = lambda _p: {"free": 50 * GB, "total": 100 * GB}
    assert b.disk_check_now() is None


def test_later_gate_rules(tmp_path):
    now = {"t": datetime(2026, 12, 16, 14, 0).astimezone()}
    clock = {"t": 1000.0}
    power = Power(**BATTERY)
    b = quiet_betrieb(tmp_path, power_reader=power, now=lambda: now["t"], clock=lambda: clock["t"], cooldown_seconds=180)
    b.refresh()
    assert b.later_gate("netzteil", others_waiting=True)[1].startswith("Später erstellen: startet, wenn")
    assert "am Netzteil" in b.later_gate("netzteil", others_waiting=False)[1]
    power.state["source"] = "netzteil"
    b.refresh()
    assert b.later_gate("netzteil", others_waiting=False) is None
    assert "heute Nacht ab 22 Uhr" in b.later_gate("nacht", others_waiting=False)[1]
    now["t"] = datetime(2026, 12, 16, 23, 30).astimezone()
    assert b.later_gate("nacht", others_waiting=False) is None
    b.engine_finished()
    clock["t"] += 60
    kind, text = b.later_gate("nacht", others_waiting=False)
    assert kind == "abkuehlen" and "Abkühlpause bis 23:32" in text
    clock["t"] += 121
    assert b.later_gate("nacht", others_waiting=False) is None


def test_memory_gate(tmp_path):
    mem = {"available": 6 * GB, "pressure": "normal"}
    b = quiet_betrieb(tmp_path, memory_reader=lambda: dict(mem))
    kind, text = b.memory_gate("entwurf")
    assert kind == "speicher" and "6,0 GB frei, 10,0 GB nötig" in text
    mem["available"] = 12 * GB
    assert b.memory_gate("entwurf") is None
    mem["pressure"] = "kritisch"
    assert "kritisch" in b.memory_gate("entwurf")[1]


# ---- caffeinate ----------------------------------------------------------------------
@pytest.fixture
def fake_caffeinate(tmp_path):
    script = tmp_path / "caffeinate"
    log = tmp_path / "caffeinate.log"
    script.write_text(
        f"#!{sys.executable}\nimport sys, time, os\n"
        f"open({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "pid = int(sys.argv[sys.argv.index('-w') + 1])\n"
        "while True:\n"
        "    try:\n        os.kill(pid, 0)\n    except OSError:\n        break\n"
        "    time.sleep(0.02)\n"
    )
    script.chmod(0o755)
    return script, log


@posix_only
def test_keep_awake_for_pid_and_hold(fake_caffeinate):
    script, log = fake_caffeinate
    ka = KeepAwake(binary=script)
    assert ka.enabled
    with ka.hold("chat"):
        wait_for(lambda: log.exists() and log.read_text())
        assert ka.view()["active"] == ["chat"]
    assert ka.view()["active"] == []
    assert log.read_text().split() == ["-i", "-w", str(os.getpid())]
    assert KeepAwake(binary=script.parent / "fehlt").enabled is False


class RecordingKeepAwake(KeepAwake):
    def __init__(self, binary):
        super().__init__(binary=binary)
        self.spawned: list[tuple[int, str]] = []

    def _spawn(self, pid, reason):
        self.spawned.append((pid, reason))
        return super()._spawn(pid, reason)


@posix_only
def test_engine_run_and_chat_keep_mac_awake(make_app, fake_caffeinate, fake_engine):
    script, log = fake_caffeinate
    fake_engine.configure(step_delay=0.02)
    ka = RecordingKeepAwake(script)
    app = make_app(keep_awake=ka)
    with open_client(app) as client:
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")
        engine_pid = fake_engine.calls[-1]["pid"]
        chat = client.post("/api/chats").json()
        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hallo"}) as r:
            read_sse(r)
        # Engine: -w <engine PID> (ends with the process); chat: -w <server PID>, ended after the answer
        assert ka.spawned == [(engine_pid, "bild"), (os.getpid(), "chat")]
        wait_for(lambda: log.exists() and f"-i -w {engine_pid}" in log.read_text())
        wait_for(lambda: ka.active() == [])


# ---- Queue --------------------------------------------------------------------
def test_battery_pause_holds_queue_until_ac(make_app, fake_engine):
    power = Power(source="akku", percent=15)
    betrieb = quiet_betrieb(Path("/tmp"), power_reader=power)
    app = make_app(betrieb=betrieb)
    studio = app.state.studio
    betrieb.home = studio.settings.home
    with open_client(app) as client:
        betrieb.refresh()
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "akku")
        got = client.get(f"/api/jobs/{job['id']}").json()
        assert got["state"] == "wartet" and "Akku bei 15 %" in got["hold"]
        status = client.get("/api/status").json()
        assert status["betrieb"]["pause_kind"] == "akku" and status["betrieb"]["power"]["percent"] == 15
        time.sleep(0.2)
        assert fake_engine.calls == []
        power.state.update(source="netzteil")
        betrieb.refresh()
        studio.jobs.wake()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")
        assert client.get(f"/api/jobs/{job['id']}").json()["hold"] is None


def test_low_disk_blocks_renders(make_app, fake_engine, settings):
    disk = {"free": 1 * GB, "total": 100 * GB}
    app = make_app(betrieb=quiet_betrieb(settings.home, disk_reader=lambda _p: dict(disk)))
    with open_client(app) as client:
        app.state.studio.betrieb.refresh()
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "platz")
        assert fake_engine.calls == []
        disk["free"] = 40 * GB
        app.state.studio.betrieb.refresh()
        app.state.studio.jobs.wake()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")


def test_later_job_waits_for_others_and_power(make_app, fake_engine, settings):
    power = Power(**BATTERY)
    betrieb = quiet_betrieb(settings.home, power_reader=power, cooldown_seconds=0)
    app = make_app(betrieb=betrieb)
    with open_client(app) as client:
        betrieb.refresh()
        later = client.post("/api/jobs", json={**JOB, "spaeter": "netzteil"}).json()
        assert later["spaeter"] == "netzteil"
        wait_for(lambda: client.get(f"/api/jobs/{later['id']}").json()["hold_kind"] == "spaeter")
        assert "am Netzteil" in client.get(f"/api/jobs/{later['id']}").json()["hold"]
        # a normal image runs despite the battery
        draft = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{draft['id']}").json()["state"] == "fertig")
        assert client.get(f"/api/jobs/{later['id']}").json()["state"] == "wartet"
        assert client.get("/api/status").json()["queue"]["later"] == 1
        power.state["source"] = "netzteil"
        betrieb.refresh()
        app.state.studio.jobs.wake()
        wait_for(lambda: client.get(f"/api/jobs/{later['id']}").json()["state"] == "fertig")


def test_patch_later(make_app, settings):
    betrieb = quiet_betrieb(settings.home, power_reader=Power(**BATTERY))
    app = make_app(betrieb=betrieb)
    with open_client(app) as client:
        betrieb.refresh()
        job = client.post("/api/jobs", json={**JOB, "spaeter": "nacht"}).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "spaeter")
        assert client.patch(f"/api/jobs/{job['id']}", json={"spaeter": "morgen"}).status_code == 422
        r = client.patch(f"/api/jobs/{job['id']}", json={"spaeter": None})
        assert r.status_code == 200 and r.json()["spaeter"] is None
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")
        assert client.patch(f"/api/jobs/{job['id']}", json={"spaeter": "netzteil"}).status_code == 409


def test_memory_watchdog_waits_then_runs(make_app, fake_engine, settings):
    mem = {"available": 2 * GB, "pressure": "normal"}
    betrieb = quiet_betrieb(settings.home, memory_reader=lambda: dict(mem), memory_poll=0.05)
    app = make_app(betrieb=betrieb)
    with open_client(app) as client:
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "speicher")
        got = client.get(f"/api/jobs/{job['id']}").json()
        assert got["state"] == "wartet" and "Startet spätestens" in got["hold"]
        assert fake_engine.calls == []
        mem["available"] = 20 * GB
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")
        assert client.get(f"/api/jobs/{job['id']}").json()["hold"] is None


def test_memory_watchdog_gives_up_after_max_wait(make_app, fake_engine, settings):
    betrieb = quiet_betrieb(
        settings.home, memory_reader=lambda: {"available": 1 * GB}, memory_poll=0.02, memory_wait_max=0.2
    )
    app = make_app(betrieb=betrieb)
    with open_client(app) as client:
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")


def test_memory_wait_can_be_cancelled(make_app, fake_engine, settings):
    betrieb = quiet_betrieb(settings.home, memory_reader=lambda: {"available": 1 * GB}, memory_poll=0.02)
    app = make_app(betrieb=betrieb)
    with open_client(app) as client:
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "speicher")
        assert client.delete(f"/api/jobs/{job['id']}").json()["state"] == "abgebrochen"
        wait_for(lambda: app.state.studio.workbench.state == "frei")
        assert fake_engine.calls == []


# ---- Worker-Gesundheit --------------------------------------------------------------------
def test_worker_crash_is_restarted(make_app, fake_engine):
    app = make_app()
    studio = app.state.studio
    original = studio.jobs._next_runnable
    calls = {"n": 0}

    def flaky(queue, skip):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("Testabsturz im Worker")
        return original(queue, skip)

    studio.jobs._next_runnable = flaky
    with open_client(app) as client:
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig", timeout=10)
        worker = client.get("/api/status").json()["betrieb"]["worker"]
        assert worker["restarts"] == 1 and worker["last_restart"]
        diag = client.get("/api/diagnose").json()
        assert diag["tasks"]["studio-jobs"]["last_error"].startswith("RuntimeError")
        assert any("studio-jobs" in e["message"] for e in diag["errors"])


def test_recover_after_crash_requeues_stale_jobs(make_app):
    app = make_app(start_workers=False)
    jobs = app.state.studio.jobs
    job = jobs.create(prompt="x", preset="entwurf", width=1216, height=896)
    job["state"] = "druckt"
    assert jobs.recover_after_crash() == 1
    assert job["state"] == "wartet" and "noch einmal eingereiht" in job["note"]


# ---- Chats: quarantine, partial answers, regenerate ------------------------------------------
def test_broken_chat_is_copied_to_defekt_and_reported(client, settings):
    good = client.post("/api/chats").json()
    bad = settings.chats_dir / ("ab" * 16 + ".json")
    bad.write_text('{"id": "kaputt", "messages": [')
    listing = client.get("/api/chats").json()
    assert [c["id"] for c in listing] == [good["id"]]
    copies = list((settings.defekt_dir / "chats").glob("*.json"))
    assert len(copies) == 1 and copies[0].read_text() == bad.read_text()
    broken = client.get("/api/status").json()["betrieb"]["broken_chats"]
    assert broken[0]["file"] == f"daten/chats/{bad.name}" and broken[0]["copy"].startswith("daten/defekt/chats/")
    client.get("/api/chats")  # do not copy again
    assert len(list((settings.defekt_dir / "chats").glob("*.json"))) == 1
    assert bad.exists()  # the original stays for a repair
    bad.write_text(json.dumps({"id": "ab" * 16, "title": "Repariert", "messages": []}))
    assert len(client.get("/api/chats").json()) == 2
    assert client.get("/api/status").json()["betrieb"]["broken_chats"] == []


def test_partial_answer_is_saved_while_generating(make_app, fake_llm, settings):
    read = threading.Event()

    class Pieces(list):
        """The model writes on only after the first piece was seen on disk, however slow the computer is."""

        def __iter__(self):
            for i, text in enumerate(super().__iter__()):
                if i:
                    read.wait(20)
                yield text

    fake_llm.script = Pieces(["Teil eins", " und zwei", " und drei"])
    app = make_app()
    app.state.studio.assistant.partial_save_seconds = 0.0
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        path = settings.chats_dir / f"{chat['id']}.json"
        seen: list[str] = []

        def on_disk():
            msgs = json.loads(path.read_text())["messages"]
            partial = [m for m in msgs if m.get("partial")]
            if partial:
                seen.append(partial[0]["content"])
                # while writing, the API hides the partial answer
                assert all(not m.get("partial") for m in client.get(f"/api/chats/{chat['id']}").json()["messages"])
            return partial

        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hallo"}) as r:
            it = r.iter_lines()
            for line in it:
                if line.startswith("event: token"):
                    break
            try:
                wait_for(on_disk, timeout=15)
            finally:
                read.set()
            for _ in it:
                pass
        final = json.loads(path.read_text())["messages"]
        assert [m["role"] for m in final] == ["user", "assistant"]
        assert final[1]["content"] == "Teil eins und zwei und drei"
        assert "partial" not in final[1] and "interrupted" not in final[1]
        assert seen and seen[0].startswith("Teil eins")


def test_crashed_answer_becomes_interrupted_and_regenerates(make_app, fake_llm, settings):
    settings.ensure_dirs()
    chat_id = "cd" * 16
    (settings.chats_dir / f"{chat_id}.json").write_text(json.dumps({
        "id": chat_id, "title": "Absturz", "created_at": "2026-12-16T08:00:00.000Z",
        "updated_at": "2026-12-16T08:00:00.000Z",
        "messages": [
            {"id": "u1", "role": "user", "content": "Erzähl was", "thinking_requested": False},
            {"id": "a1", "role": "assistant", "content": "Es war einmal", "partial": True},
        ],
    }))
    app = make_app()
    with open_client(app) as client:
        msgs = client.get(f"/api/chats/{chat_id}").json()["messages"]
        assert msgs[1]["interrupted"] is True and "partial" not in msgs[1]
        with client.stream("POST", f"/api/chats/{chat_id}/regenerate", json={}) as r:
            events = read_sse(r)
        assert events[-1][0] == "done"
        msgs = client.get(f"/api/chats/{chat_id}").json()["messages"]
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[1]["content"] == "Hallo Welt!" and not msgs[1].get("interrupted")
        # Qwen got only the question, not the cancelled answer
        assert fake_llm.messages[-1][-1] == {"role": "user", "content": "Erzähl was"}
        empty = client.post("/api/chats").json()
        assert client.post(f"/api/chats/{empty['id']}/regenerate").status_code == 409
        assert client.post(f"/api/chats/{'ef' * 16}/regenerate").status_code == 404


def test_error_mid_answer_keeps_partial_as_interrupted(make_app, fake_llm, settings):
    class Boom(Exception):
        pass

    def stream(prompt, max_tokens):
        from studio_server.llm import Chunk

        yield Chunk(text="Anfang", tokens=1)
        time.sleep(0.05)
        raise Boom("GPU weg")

    fake_llm.stream = stream
    fake_llm.loaded = True
    app = make_app()
    app.state.studio.assistant.partial_save_seconds = 0.0
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hi"}) as r:
            events = read_sse(r)
        assert events[-1][0] == "error"
        msgs = client.get(f"/api/chats/{chat['id']}").json()["messages"]
        assert msgs[-1]["interrupted"] is True and msgs[-1]["content"] == "Anfang"
        assert "GPU weg" in msgs[-1]["error"]


# ---- Export -------------------------------------------------------------------------------
def test_export_zip_has_chats_and_images_but_no_secrets(client, settings, fake_engine):
    secret = "geheim-4711-zugang"
    (settings.daten_dir / "zugangscode.txt").write_text(secret)
    (settings.daten_dir / "sitzungsschluessel.txt").write_text(secret)
    chat = client.post("/api/chats").json()
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Wie geht's?"}) as r:
        read_sse(r)
    job = client.post("/api/jobs", json=JOB).json()
    wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")
    image = client.get("/api/images").json()["items"][0]

    r = client.get("/api/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert 'attachment; filename="studio-export-' in r.headers["content-disposition"]
    assert secret.encode() not in r.content
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(zf.namelist())
    assert f"chats/{chat['id']}.json" in names and f"chats/{chat['id']}.md" in names
    assert f"bilder/{image['file']}" in names and f"bilder/{image['id']}.json" in names
    assert "LIESMICH.txt" in names
    assert not any("zugangscode" in n or "sitzung" in n or n.startswith("daten/") for n in names)
    assert "## Du" in zf.read(f"chats/{chat['id']}.md").decode()
    meta = json.loads(zf.read(f"bilder/{image['id']}.json"))
    assert meta["prompt"] == JOB["prompt"] and "url" not in meta
    assert zf.read(f"bilder/{image['file']}") == (settings.bilder_dir / image["file"]).read_bytes()

    only_chats = zipfile.ZipFile(io.BytesIO(client.get("/api/export?bilder=false").content))
    assert not any(n.startswith("bilder/") for n in only_chats.namelist())
    assert client.get("/api/export?bilder=false&chats=false&videos=false").status_code == 422


def test_export_takes_the_files_of_the_chats_and_the_videos_along(client, settings):
    note, photo = b"Kaution: 900 Euro", io.BytesIO()
    Image.new("RGB", (80, 80), "red").save(photo, "PNG")
    headers, studio = {"content-type": "application/octet-stream"}, client.app.state.studio
    chats = [client.post("/api/chats", json={"title": "Umzug: Köln/Bonn"}).json() for _ in range(2)]
    for chat in chats:
        client.patch(f"/api/chats/{chat['id']}", json={"title": "Umzug: Köln/Bonn"})
        docs = [client.post("/api/dokumente?name=Vertrag.txt", content=note, headers=headers).json()["id"] for _ in range(2)]
        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Was steht da?", "documents": docs}) as r:
            read_sse(r)
        picture = studio.chat_images.save(photo.getvalue(), "Flur.heic.png")
        path = settings.chats_dir / f"{chat['id']}.json"
        stored = json.loads(path.read_text())
        stored["messages"][0]["images"] = [{"id": picture["id"], "name": picture["name"]}]
        path.write_text(json.dumps(stored))
    videos = studio.videos
    for name, state, deleted in (("a", "done", None), ("b", "done", "2026-12-01T00:00:00Z"), ("c", "failed", None)):
        row = {"id": name * 16, "title": "Katze am Meer", "prompt": "eine Katze", "state": state, "suffix": ".mp4", "deleted_at": deleted}
        videos.rows[row["id"]] = row
        videos.folder(row).mkdir(parents=True, exist_ok=True)
        videos.path(row, ".mp4").write_bytes(b"film " + name.encode())
    studio.documents.original(docs[0]).unlink()  # as in chats from before Studio kept the files

    zf = zipfile.ZipFile(io.BytesIO(client.get("/api/export").content))
    names = set(zf.namelist())
    assert {n for n in names if n.startswith("dateien/")} == {
        "dateien/Umzug Köln Bonn/Vertrag.txt", "dateien/Umzug Köln Bonn/Flur.heic.jpg",
        "dateien/Umzug Köln Bonn (2)/Vertrag.txt", "dateien/Umzug Köln Bonn (2)/Vertrag (2).txt", "dateien/Umzug Köln Bonn (2)/Flur.heic.jpg"}
    assert zf.read("dateien/Umzug Köln Bonn (2)/Vertrag.txt") == note
    assert {n for n in names if n.startswith("videos/")} == {"videos/Katze am Meer.mp4", "videos/Katze am Meer.json"}
    assert zf.read("videos/Katze am Meer.mp4") == b"film a" and json.loads(zf.read("videos/Katze am Meer.json"))["prompt"] == "eine Katze"
    readme = zf.read("LIESMICH.txt").decode()
    assert "Dateien und Fotos aus den Chats: 5 (" in readme and "Videos: 1 (" in readme and "nicht ausgewählt" not in readme
    assert "nur den Text aufgehoben, er steht im Chat:\n- Vertrag.txt\n" in readme
    assert "stehen auch frühere Antworten und frühere Fassungen von Fragen" in readme
    assert "Storyboards" in readme and "Einstellungen > Sicherung" in readme

    small = zipfile.ZipFile(io.BytesIO(client.get("/api/export?dateien=false&videos=false").content))
    assert not any(n.startswith(("dateien/", "videos/")) for n in small.namelist())
    assert "nicht ausgewählt: Dateien und Fotos aus den Chats, Videos" in small.read("LIESMICH.txt").decode()
    english = zipfile.ZipFile(io.BytesIO(client.get("/api/export?bilder=false&lang=en").content))  # the language of the window, not of the setting
    assert "README.txt" in english.namelist() and any(n.startswith("files/") for n in english.namelist())


def test_the_disk_list_names_videos_and_the_files_of_chats(client, settings):
    videos = settings.media_path("videos")
    (videos / "trash").mkdir(parents=True)
    (videos / "a.mp4").write_bytes(b"x" * 500_000)
    (videos / "trash" / "b.mp4").write_bytes(b"x" * 90_000)
    settings.data_path("documents").mkdir(parents=True, exist_ok=True)
    (settings.data_path("documents") / "c.bin").write_bytes(b"x" * 300)
    usage = client.get("/api/diagnose").json()["usage"]
    assert 500_000 <= usage["videos"] < 590_000 and usage["papierkorb"] >= 90_000 and usage["anhaenge"] >= 300


# ---- Diagnose -------------------------------------------------------------------------------
def test_diagnose_has_versions_metrics_and_no_prompts(client, settings, fake_engine):
    prompt = "streng geheimer Bildwunsch 12345"
    job = client.post("/api/jobs", json={**JOB, "prompt": prompt}).json()
    wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")
    chat = client.post("/api/chats").json()
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "vertrauliche Frage 999"}) as r:
        events = read_sse(r)
    assert events[-1][1]["stats"]["first_token_seconds"] >= 0
    fake_engine.configure(mode="fail")
    failed = client.post("/api/jobs", json={**JOB, "prompt": prompt}).json()
    wait_for(lambda: client.get(f"/api/jobs/{failed['id']}").json()["state"] == "fehler")
    logging.getLogger("studio.test").warning("Probe: token=abcdef123456 bleibt geheim")

    r = client.get("/api/diagnose")
    assert r.status_code == 200
    d = r.json()
    text = json.dumps(d, ensure_ascii=False)
    assert prompt not in text and "vertrauliche Frage" not in text and "abcdef123456" not in text
    # A line of the engine can quote the prompt: the job shows it, the diagnostics do not
    assert "Something went wrong in the sampler" in client.get(f"/api/jobs/{failed['id']}").json()["error"]
    assert "Something went wrong" not in text and "(Code 1)" in d["job_errors"][0]["message"]
    names = {v["name"] for v in d["versions"]}
    assert {"Cloudfree Studio", "Python"} <= names
    assert d["engine"]["version"] == ENGINE_VERSION
    assert d["metrics"]["chat"]["count"] == 1
    assert d["metrics"]["render"]["entwurf"]["count"] == 1
    assert d["metrics"]["render"]["entwurf"]["last"]["sheet"] == job["sheet"]
    assert d["job_errors"][0]["sheet"] == failed["sheet"]
    assert any("token=***" in e["message"] for e in d["errors"])
    assert set(d["usage"]) >= {"bilder", "chats", "modelle", "papierkorb"}
    assert d["log_file"] == "daten/logs/studio.log"
    assert json.loads(settings.metrics_file.read_text())["chat"][0]["first_token_seconds"] >= 0


def test_diagnose_names_graphics_cards_and_engine_builds(client, settings, tmp_path, monkeypatch):
    from studio_server import diagnostics, hardware, platform_support

    def get(lang="en"):
        rows = client.get("/api/diagnose", headers={"X-Cloudfree-Lang": lang}).json()["versions"]
        return {v["name"]: v["version"] for v in rows}

    for name in ("STUDIO_LLAMA_SERVER", "STUDIO_SDCPP_BIN"):
        monkeypatch.delenv(name, raising=False)
    hw = hardware.Hardware(os="windows", os_version="11", arch="x64", cpu="x", cpu_cores=8, ram_bytes=1, gpus=[
        hardware.Gpu(name="NVIDIA GeForce RTX 4070", vendor="nvidia", vram_bytes=12282 * 1024**2, driver="580.88"),
        hardware.Gpu(name="Intel(R) UHD Graphics 770", vendor="intel")])
    monkeypatch.setattr(hardware, "_cache", hw)
    monkeypatch.setattr(platform_support, "apple_silicon", lambda: False)  # also when the test runs on such a Mac
    assert not {"llama.cpp", "stable-diffusion.cpp"} & set(get())  # none installed
    for folder, program, variant in (("llama.cpp/b13368", "llama-server", "cuda-13.5"),
                                     ("sd.cpp/master-1257-9496c7b", "sd-cli", "cuda12")):
        build = settings.engine_root / folder
        build.mkdir(parents=True)
        (build / platform_support.exe(program)).write_bytes(b"x")
        (build / ".variant").write_text(variant + "\n")
    found = get()
    assert found["GPU"] == "NVIDIA GeForce RTX 4070, 12282 MB, driver 580.88; Intel(R) UHD Graphics 770"
    assert found["llama.cpp"] == "b13368 (cuda-13.5)" and found["stable-diffusion.cpp"] == "master-1257-9496c7b (cuda12)"
    assert "Treiber 580.88" in get("de")["GPU"]
    # A program from another place: no path, it can hold the person's name
    own = tmp_path / "Erika" / platform_support.exe("llama-server")
    own.parent.mkdir()
    own.write_bytes(b"x")
    monkeypatch.setenv("STUDIO_LLAMA_SERVER", str(own))
    assert get()["llama.cpp"] == "custom"
    monkeypatch.setattr(hardware, "_cache", hardware.Hardware(
        os="macos", os_version="26", arch="arm64", cpu="Apple M5", cpu_cores=10, ram_bytes=1,
        gpus=[hardware.Gpu(name="Apple M5", vendor="apple")]))
    assert "GPU" not in get()
    # On Apple silicon the diagnostics do not even look at the hardware for this
    monkeypatch.setattr(platform_support, "apple_silicon", lambda: True)
    monkeypatch.setattr(hardware, "detect", lambda: pytest.fail("the hardware was probed"))
    assert diagnostics.graphics() == []


def test_error_ring_and_redaction():
    ring = ErrorRing(size=3)
    lg = logging.getLogger("studio.ringtest")
    lg.addHandler(ring)
    try:
        lg.info("nur Info")
        for i in range(4):
            lg.error("Fehler %d mit password=hunter22x", i)
        try:
            raise ValueError("kaputt: session=abcd1234")
        except ValueError:
            lg.exception("Ausnahme")
    finally:
        lg.removeHandler(ring)
    items = ring.items()
    assert len(items) == 3 and items[0]["message"].startswith("Ausnahme (ValueError")
    assert all("hunter22x" not in i["message"] and "abcd1234" not in i["message"] for i in items)
    assert redact("Zugangscode: 4711-2222") == "Zugangscode: ***"
    assert redact("key frame B-0012") == "key frame B-0012"
    assert redact("POST /mcp?access_token=abcd1234&auth=efgh5678&x=1") == "POST /mcp?access_token=***&auth=***&x=1"


def test_setup_logging_writes_private_file_without_secrets(tmp_path):
    root = logging.getLogger()
    before = list(root.handlers)
    level = root.level
    try:
        path = setup_logging(tmp_path / "logs")
        logging.getLogger("studio.test").warning("Start mit token=supergeheim99")
        # the address of a connected program can hold a key anywhere
        with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200))) as web:
            web.get("http://127.0.0.1:3000/s/pfadgeheim77/mcp")
        for h in root.handlers:
            h.flush()
        text = path.read_text()
        assert "token=***" in text and "supergeheim99" not in text and "pfadgeheim77" not in text
        assert mode_is(path, 0o600)
        assert mode_is(path.parent, 0o700)
        assert any(isinstance(f, RedactFilter) for h in root.handlers for f in h.filters)
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()
        for name in ("uvicorn",):
            for h in list(logging.getLogger(name).handlers):
                if h not in before:
                    logging.getLogger(name).removeHandler(h)
        root.setLevel(level)
        for name in ("httpx", "httpcore"):
            logging.getLogger(name).setLevel(logging.NOTSET)


# ---- Engine-Update ----------------------------------------------------------------------------
def make_engine_home(tmp_path: Path, versions=("v1",)) -> Path:
    home = tmp_path / "home"
    # existing install in the legacy (German) layout: engine/aktuell
    (home / "daten").mkdir(parents=True)
    for v in versions:
        d = home / "engine" / v
        d.mkdir(parents=True)
        b = d / "draw-things-cli"
        b.write_text(FAKE_ENGINE.format(python=sys.executable))
        b.chmod(0o755)
    return home


def test_resolve_engine_symlink_and_releases(tmp_path):
    root = tmp_path / "engine"
    (root / ENGINE_VERSION).mkdir(parents=True)
    choice = resolve_engine(root)
    assert choice.version == ENGINE_VERSION and choice.sha256 == ENGINE_SHA256 and not choice.via_link
    (root / "v99").mkdir()
    (root / "v99" / "draw-things-cli").write_text("x")
    os.symlink("v99", root / "aktuell")
    choice = resolve_engine(root)
    assert choice.version == "v99" and choice.binary == (root / "v99" / "draw-things-cli").resolve()
    assert choice.released is False and choice.sha256 is None
    (root / "freigaben.json").write_text(json.dumps({"v99": {"sha256": "a" * 64}}))
    choice = resolve_engine(root)
    assert choice.released and choice.sha256 == "a" * 64
    assert installed_versions(root) == ["v99"]


def test_unreleased_engine_blocks_jobs(tmp_path, fake_engine):
    engine = DrawThingsEngine(
        binary=fake_engine.binary, models_dir=fake_engine.models_dir, work_dir=tmp_path / "arbeit",
        model_sizes={}, cli_temp_dir=fake_engine.cli_temp, side_effect_dir=fake_engine.side_effect,
        version="v99", released=False,
    )
    status = engine.check()
    assert not status.ready and "Die Version v99 der Bild-Engine ist für Studio noch nicht geprüft" in status.detail
    assert engine.metadata("entwurf")["engine_version"] == "v99"


def test_config_follows_current_link(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_ENGINE_BIN", raising=False)
    monkeypatch.delenv("STUDIO_ENGINE_SHA256", raising=False)
    home = make_engine_home(tmp_path, versions=(ENGINE_VERSION, "v99"))
    s = load_settings(home=home)
    assert s.engine_version == ENGINE_VERSION and s.engine_released and s.engine_sha256 == ENGINE_SHA256
    os.symlink("v99", home / "engine" / "aktuell")
    s = load_settings(home=home)
    assert s.engine_version == "v99" and s.engine_released is False and s.engine_sha256 == ""
    assert s.engine_bin == (home / "engine" / "v99" / "draw-things-cli").resolve()


def test_compare_images_verdicts(tmp_path):
    from PIL import Image

    a = Image.new("RGB", (100, 100), (10, 20, 30))
    a.save(tmp_path / "a.png")
    a.save(tmp_path / "same.png")
    noisy = a.copy()
    noisy.putpixel((1, 1), (11, 20, 30))
    noisy.save(tmp_path / "noise.png")
    far = Image.new("RGB", (100, 100), (200, 20, 30))
    far.save(tmp_path / "far.png")
    assert engine_check.compare_images(tmp_path / "a.png", tmp_path / "same.png")["verdict"] == "bitgleich"
    n = engine_check.compare_images(tmp_path / "a.png", tmp_path / "noise.png")
    assert n["verdict"] == "rauschen" and n["max_diff"] == 1 and n["changed_fraction"] == 0.0001
    f = engine_check.compare_images(tmp_path / "a.png", tmp_path / "far.png")
    assert f["verdict"] == "abweichend" and f["psnr"] < 20


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@posix_only
def test_engine_check_reference_compare_and_release(tmp_path, fake_engine):
    home = make_engine_home(tmp_path, versions=("v1", "v2"))
    ref = home / "engine" / "referenz"
    ref.mkdir()
    (ref / "prompt.txt").write_text("a watchmaker")

    def factory(**kw):
        return DrawThingsEngine(**kw, model_sizes={}, cli_temp_dir=fake_engine.cli_temp,
                                side_effect_dir=fake_engine.side_effect)

    common = dict(home=home, presets=["entwurf"], studio_port=_free_port(), min_free_gb=0,
                  models_dir=fake_engine.models_dir, engine_factory=factory, say=lambda _m: None)
    made = engine_check.run_check(version="v1", make_reference=True, **common)
    assert made["results"]["entwurf"]["verdict"] == "referenz" and (ref / "entwurf-s42.png").is_file()

    report = engine_check.run_check(version="v2", release=True, **common)
    assert report["ok"] and report["results"]["entwurf"]["verdict"] == "bitgleich"
    assert os.readlink(home / "engine" / "aktuell") == "v2"
    releases = json.loads((home / "engine" / "freigaben.json").read_text())
    assert releases["v2"]["ergebnis"] == {"entwurf": "bitgleich"} and len(releases["v2"]["sha256"]) == 64
    assert list((ref / "pruefungen").glob("v2-*.json"))

    # the reference shows something else: different, no release, the symlink stays
    from PIL import Image, ImageDraw

    with Image.open(ref / "entwurf-s42.png") as im:
        changed = im.convert("RGB")
    ImageDraw.Draw(changed).rectangle((0, 0, 400, 300), fill=(255, 0, 0))
    changed.save(ref / "entwurf-s42.png")
    with pytest.raises(engine_check.CheckError) as err:
        engine_check.run_check(version="v1", release=True, **common)
    assert err.value.code == 2 and "weicht ab" in str(err.value)
    assert os.readlink(home / "engine" / "aktuell") == "v2"
    assert list((ref / "pruefungen").glob("entwurf-v1-*.png"))  # kept for inspection
    forced = engine_check.run_check(version="v1", release=True, force=True, **common)
    assert forced["ok"] is False and os.readlink(home / "engine" / "aktuell") == "v1"


def test_engine_check_refuses_while_studio_busy(tmp_path, monkeypatch):
    home = make_engine_home(tmp_path)
    (home / "engine" / "referenz").mkdir()
    (home / "engine" / "referenz" / "prompt.txt").write_text("x")
    monkeypatch.setattr(engine_check, "studio_busy", lambda port: "Qwen ist in Studio geladen.")
    with pytest.raises(engine_check.CheckError) as err:
        engine_check.run_check(home=home, version="v1", presets=["entwurf"], min_free_gb=0, say=lambda _m: None)
    assert err.value.code == 3 and "Qwen" in str(err.value)
