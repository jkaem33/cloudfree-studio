"""Status und Steuerung (16.12.2026): Restzeit mit Wärmemodell, Warteschlange steuern
(Reihenfolge, „Als Nächstes“, Pausieren), echte Speicherwerte und die Einstellungsseite.
Alles mit der unechten Engine, kein echtes Modell.
"""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from studio_server import speicher
from studio_server.engine import PHASE_SAMPLING, THERMAL_FACTOR, EngineProgress
from studio_server.timing import Waerme

from conftest import quiet_betrieb, wait_for

JOB = {"prompt": "a lighthouse at dawn", "preset": "entwurf", "width": 1216, "height": 896, "seed": 7}


def open_client(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


# ---- Wärmemodell -----------------------------------------------------------------
def progress_at(step: int, rates: list[float], steps: int = 40) -> EngineProgress:
    """Fortschritt, bei dem Schritt `step` gerade beginnt; rates[i] = Dauer von Schritt i+1."""
    p = EngineProgress(steps=steps, width=1216, height=896, started=0.0)
    t = 10.0  # Laden
    for k in range(1, step + 1):
        p._enter_step(k, t)
        if k <= len(rates):
            t += rates[k - 1]
    return p


def test_thermal_model_matches_lab_reference():
    # LABOR.md l: Referenz-Final 40 Schritte, r0 = 4,1 s -> Modell 231 s von Schritt 1 bis 40
    p = progress_at(4, [4.1] * 3)
    assert p.first_rate() == 4.1 or abs(p.first_rate() - 4.1) < 1e-9
    now = p.step_started
    left = p.thermal_left(now, THERMAL_FACTOR)
    assert left is not None
    assert 225 < 3 * 4.1 + left < 245  # Labor: Modell 231 s, gemessen 238 s
    # Die Restzeit nimmt max(Modell, letzte Schritte) und ist nie optimistischer als das Modell
    rest = p.remaining(now, expected_total=0.0, thermal_factor=THERMAL_FACTOR)
    assert rest >= left


def test_thermal_model_never_below_recent_steps():
    # Chip schon heißer als das Modell erwartet (z. B. Sommer): die letzten Schritte gewinnen
    rates = [4.0, 4.0, 4.0] + [9.0] * 10
    p = progress_at(14, rates)
    now = p.step_started
    simple = (p.steps - p.done_steps) * p.step_rate()
    assert p.remaining(now, 0.0, THERMAL_FACTOR) >= simple
    assert p.chip_warm() is True


def test_chip_not_warm_on_steady_draft():
    p = progress_at(7, [4.2] * 6, steps=8)
    assert p.chip_warm() is False
    assert p.step_rate() is not None and abs(p.step_rate() - 4.2) < 1e-6


def test_waerme_learns_only_from_long_runs(tmp_path):
    path = tmp_path / "waerme.json"
    w = Waerme(path, THERMAL_FACTOR)
    assert w.factor == THERMAL_FACTOR and w.view()["quelle"] == "Richtwert"
    # Entwurf: zu kurz, zählt nicht
    assert not w.learn(first_rate=4.0, last_rate=4.4, sampling_seconds=34, steps=8)
    assert not path.exists()
    # Final: lang genug
    assert w.learn(first_rate=4.0, last_rate=7.2, sampling_seconds=230, steps=40)
    assert abs(w.factor - 1.8) < 1e-9 and w.runs == 1
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert w.learn(first_rate=4.0, last_rate=8.0, sampling_seconds=240, steps=40)
    assert 1.8 < w.factor < 2.0
    again = Waerme(path, THERMAL_FACTOR)
    assert abs(again.factor - w.factor) < 0.01 and again.runs == 2
    assert again.view()["quelle"] == "gemessen" and again.view()["dauer_s_pro_schritt"] == 8.0
    # Unsinn wird begrenzt
    assert w.learn(first_rate=1.0, last_rate=50.0, sampling_seconds=300, steps=40)
    assert w.factor <= 3.0


def test_final_rate_and_sampling_seconds():
    p = progress_at(20, [4.0] * 19 + [6.0], steps=20)
    p._enter_saving(p.step_started + 6.0)
    assert p.sampling_seconds is not None and p.sampling_seconds > 80
    assert p.final_rate() is not None and 4.0 < p.final_rate() <= 6.0


def test_running_job_reports_rate_and_warmth(make_app, fake_engine):
    fake_engine.configure(step_delay=0.12, steps_override=None)
    app = make_app()
    with open_client(app) as client:
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: (client.get(f"/api/jobs/{job['id']}").json().get("step") or 0) >= 5, timeout=10)
        running = client.get(f"/api/jobs/{job['id']}").json()
        if running["state"] == "druckt" and running.get("phase") == PHASE_SAMPLING:
            assert isinstance(running["seconds_per_step"], (int, float))
            assert running["chip_warm"] in (True, False)
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig", timeout=15)


# ---- Warteschlange steuern ----------------------------------------------------------
def test_pause_reorder_next_and_resume(make_app, settings):
    app = make_app()
    with open_client(app) as client:
        r = client.patch("/api/warteschlange", json={"pausiert": True})
        assert r.status_code == 200 and r.json()["paused"] is True
        a = client.post("/api/jobs", json={**JOB, "seed": 1}).json()
        b = client.post("/api/jobs", json={**JOB, "seed": 2}).json()
        c = client.post("/api/jobs", json={**JOB, "seed": 3}).json()
        wait_for(lambda: client.get(f"/api/jobs/{a['id']}").json()["hold_kind"] == "nutzer")
        assert "angehalten" in client.get(f"/api/jobs/{a['id']}").json()["hold"]
        assert client.get("/api/status").json()["queue"]["paused"] is True

        def order():
            return [j["id"] for j in client.get("/api/jobs").json() if j["state"] == "wartet"]

        assert order() == [a["id"], b["id"], c["id"]]
        # Ziehen: c vor a
        r = client.post("/api/jobs/reihenfolge", json={"ids": [c["id"], a["id"], b["id"]]})
        assert r.status_code == 200, r.text
        assert order() == [c["id"], a["id"], b["id"]]
        # Nur ein Teil: a und b tauschen ihre Plätze, c bleibt vorn
        client.post("/api/jobs/reihenfolge", json={"ids": [b["id"], a["id"]]})
        assert order() == [c["id"], b["id"], a["id"]]
        # Als Nächstes
        r = client.post(f"/api/jobs/{a['id']}/als-naechstes")
        assert r.status_code == 200
        assert order() == [a["id"], c["id"], b["id"]]
        # Fehler
        assert client.post("/api/jobs/unbekannt/als-naechstes").status_code == 404
        assert client.post("/api/jobs/reihenfolge", json={"ids": ["unbekannt"]}).status_code == 404
        assert client.post("/api/jobs/reihenfolge", json={"ids": []}).status_code == 422
        # Fortsetzen: alle laufen in der neuen Reihenfolge
        r = client.patch("/api/warteschlange", json={"pausiert": False})
        assert r.json()["paused"] is False
        wait_for(lambda: all(client.get(f"/api/jobs/{j['id']}").json()["state"] == "fertig" for j in (a, b, c)),
                 timeout=15)
        jobs = {j["id"]: j for j in client.get("/api/jobs").json()}
        assert jobs[a["id"]]["sheet"] < jobs[b["id"]]["sheet"]  # Blattnummern bleiben
        started = sorted((jobs[x["id"]]["started_at"], x["id"]) for x in (a, b, c))
        assert [i for _, i in started] == [a["id"], c["id"], b["id"]]
        assert jobs[a["id"]]["hold"] is None
        # Nicht mehr wartend: 409
        assert client.post(f"/api/jobs/{a['id']}/als-naechstes").status_code == 409


def test_pause_survives_restart(make_app, settings):
    app = make_app()
    with open_client(app) as client:
        client.patch("/api/warteschlange", json={"pausiert": True})
        job = client.post("/api/jobs", json=JOB).json()
    raw = json.loads(settings.jobs_file.read_text())
    assert raw["pausiert"] is True
    assert isinstance(next(j for j in raw["jobs"] if j["id"] == job["id"])["order"], (int, float))
    app = make_app()
    with open_client(app) as client:
        assert client.get("/api/warteschlange").json()["paused"] is True
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "nutzer")
        assert client.get(f"/api/jobs/{job['id']}").json()["state"] == "wartet"


def test_next_takes_later_job_back_into_queue(make_app, settings):
    app = make_app()
    with open_client(app) as client:
        client.patch("/api/warteschlange", json={"pausiert": True})
        first = client.post("/api/jobs", json=JOB).json()
        later = client.post("/api/jobs", json={**JOB, "preset": "final", "spaeter": "netzteil"}).json()
        r = client.post(f"/api/jobs/{later['id']}/als-naechstes").json()
        assert r["spaeter"] is None
        waiting = [j["id"] for j in client.get("/api/jobs").json() if j["state"] == "wartet"]
        assert waiting == [later["id"], first["id"]]


def test_old_jobs_file_gets_order_by_age(make_app, settings):
    settings.ensure_dirs()
    old = {"next_sheet": 3, "jobs": [
        {"id": "j2", "sheet": "B-0002", "prompt": "b", "preset": "entwurf", "width": 1216, "height": 896,
         "seed": 2, "state": "wartet", "created_at": "2026-12-16T10:00:02.000Z", "engine": "drawthings"},
        {"id": "j1", "sheet": "B-0001", "prompt": "a", "preset": "entwurf", "width": 1216, "height": 896,
         "seed": 1, "state": "wartet", "created_at": "2026-12-16T10:00:01.000Z", "engine": "drawthings"},
    ], "pausiert": True}
    settings.jobs_file.write_text(json.dumps(old))
    app = make_app()
    with open_client(app) as client:
        waiting = [j["id"] for j in client.get("/api/jobs").json() if j["state"] == "wartet"]
        assert waiting == ["j1", "j2"]


# ---- Speicher ---------------------------------------------------------------------
def test_memory_view_splits_studio_engine_and_others():
    sizes = {1: 21 * 2**30, 2: 3 * 2**30, 3: 3 * 2**30}
    v = speicher.view(memory={"total": 32 * 2**30, "available": 4 * 2**30, "pressure": "normal", "swap_used": 0},
                      llm_state="ready", engine_pid=2, helper_pid=3, measure=sizes.get, own_pid=1)
    assert v["studio"] == {"bytes": 21 * 2**30, "qwen": "ready"}
    assert v["engine"] == {"bytes": 3 * 2**30} and v["helper"] == {"bytes": 3 * 2**30}
    assert v["used"] == 28 * 2**30 and v["others"] == 1 * 2**30
    # Nichts messbar: None statt erfundener Zahlen
    v = speicher.view(memory={}, llm_state="unloaded", engine_pid=None, helper_pid=None,
                      measure=lambda pid: None, own_pid=1)
    assert v["used"] is None and v["others"] is None and v["engine"] is None and v["studio"]["bytes"] is None


def test_footprint_of_own_process_is_real():
    own = speicher.footprint(os.getpid())
    assert own is None or own > 10 * 2**20  # macOS: echter Footprint; sonst ehrlich None
    assert speicher.footprint(None) is None and speicher.footprint(-1) is None


def test_memory_endpoint(make_app, settings):
    mem = {"available": 12 * 2**30, "total": 32 * 2**30, "pressure": "normal", "swap_used": 0}
    app = make_app(betrieb=quiet_betrieb(settings.home, memory_reader=lambda: dict(mem)))
    with open_client(app) as client:
        r = client.get("/api/speicher")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 32 * 2**30 and body["available"] == 12 * 2**30
        assert body["studio"]["qwen"] == "unloaded"
        assert body["engine"] is None  # kein Render: keine Engine
        if body["studio"]["bytes"] is not None:
            assert body["others"] == max(0, 20 * 2**30 - body["studio"]["bytes"])


# ---- Einstellungen ------------------------------------------------------------------
def test_settings_defaults_and_changes(make_app, settings):
    app = make_app()
    with open_client(app) as client:
        s = client.get("/api/einstellungen").json()
        assert s["leerlauf_minuten"] is None and s["leerlauf_standard"] == 15.0
        assert s["standardformat"] == "quer" and s["papierkorb_tage"] is None
        assert s["wirksam"]["nacht_ab"] == 22 and s["wirksam"]["abkuehlen_minuten"] == 3
        assert s["standard"] == {"nacht_ab": 22, "abkuehlen_minuten": 3.0}
        assert "quer" in s["auswahl"]["standardformat"] and s["waerme"]["faktor"] == THERMAL_FACTOR

        r = client.patch("/api/einstellungen", json={"leerlauf_minuten": 30, "standardformat": "hoch",
                                                     "nacht_ab": 0, "abkuehlen_minuten": 0})
        assert r.status_code == 200, r.text
        assert client.get("/api/status").json()["llm"]["idle_unload_minutes"] == 30
        studio = app.state.studio
        assert studio.betrieb.night_start_hour == 0 and studio.betrieb.cooldown_seconds == 0
        path = settings.daten_dir / "einstellungen.json"
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert json.loads(path.read_text())["standardformat"] == "hoch"
        # zurück auf Standard
        client.patch("/api/einstellungen", json={"leerlauf_minuten": None, "nacht_ab": None})
        assert client.get("/api/status").json()["llm"]["idle_unload_minutes"] == 15
        assert studio.betrieb.night_start_hour == 22

        for bad in ({"leerlauf_minuten": 7}, {"standardformat": "riesig"}, {"papierkorb_tage": 1},
                    {"nacht_ab": 12}, {"abkuehlen_minuten": True}):
            assert client.patch("/api/einstellungen", json=bad).status_code == 422, bad
    # bleibt über einen Neustart
    app = make_app()
    with open_client(app) as client:
        assert client.get("/api/einstellungen").json()["standardformat"] == "hoch"


def test_night_from_midnight_only_until_seven(settings):
    from studio_server.betrieb import Betrieb

    hour = {"h": 23}
    b = Betrieb(home=settings.home, power_reader=None, memory_reader=None, disk_reader=None,
                now=lambda: datetime(2026, 12, 16, hour["h"], 0).astimezone())
    b.night_start_hour = 0
    assert b.is_night() is False
    hour["h"] = 3
    assert b.is_night() is True
    hour["h"] = 8
    assert b.is_night() is False
    b.night_start_hour = 21
    hour["h"] = 21
    assert b.is_night() is True


def _trash_entry(settings, entry_id: str, days_ago: float) -> None:
    trash = settings.bilder_trash_dir
    trash.mkdir(parents=True, exist_ok=True)
    when = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")
    (trash / f"{entry_id}.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 20)
    (trash / f"{entry_id}.json").write_text(json.dumps({
        "id": entry_id, "file": f"{entry_id}.png", "trash_file": f"{entry_id}.png", "sheet": "B-0001",
        "prompt": "p", "preset": "entwurf", "width": 1216, "height": 896, "trashed_at": when,
    }))


def test_trash_purge_only_when_set(make_app, settings):
    settings.ensure_dirs()
    old_id = "20261101-100000-aaaa"
    new_id = "20261215-100000-bbbb"
    _trash_entry(settings, old_id, 40)
    _trash_entry(settings, new_id, 2)
    app = make_app()
    with open_client(app) as client:
        assert len(client.get("/api/papierkorb").json()["items"]) == 2  # ohne Einstellung bleibt alles
        r = client.patch("/api/einstellungen", json={"papierkorb_tage": 30})
        assert r.status_code == 200 and r.json()["papierkorb_tage"] == 30
        items = client.get("/api/papierkorb").json()["items"]
        assert [i["id"] for i in items] == [new_id]
        assert not (settings.bilder_trash_dir / f"{old_id}.png").exists()
        assert (settings.bilder_trash_dir / f"{new_id}.png").exists()
        client.patch("/api/einstellungen", json={"papierkorb_tage": None})
        assert client.get("/api/einstellungen").json()["papierkorb_tage"] is None


# ---- Prompt-Helfer hinter dem Bildauftrag ------------------------------------------------
def test_prompt_helper_queues_behind_image_job(make_app, fake_engine, fake_llm):
    """„Danach verbessern“: Der Helfer wartet sichtbar hinter dem laufenden Bild und läuft danach."""
    from conftest import read_sse

    fake_engine.configure(hold_at=1)
    fake_llm.script = ["A lighthouse ", "in fog."]
    app = make_app()
    with open_client(app) as client:
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: fake_engine.holding, timeout=10)
        import threading

        threading.Timer(0.5, fake_engine.release).start()
        with client.stream("POST", "/api/prompt-helper", json={"idea": "Leuchtturm im Nebel"}) as r:
            events = read_sse(r)
        waits = [d for e, d in events if e == "waiting"]
        assert waits, events
        assert waits[0]["holder"] == "bild"
        assert waits[0]["reason"] == f"Bildauftrag {job['sheet']} rechnet · Verbessern startet danach"
        assert events[-1][0] == "done" and events[-1][1]["prompt"] == "A lighthouse in fog."
        assert client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig"


# ---- Review-Korrekturen ---------------------------------------------------------
def test_pause_while_job_waits_for_memory_never_starts_it(make_app, fake_engine, settings):
    # Der Auftrag hält schon die Werkbank und wartet auf Arbeitsspeicher (_preflight)
    from studio_server.betrieb import GB

    mem = {"available": 1 * GB, "pressure": "normal"}
    betrieb = quiet_betrieb(settings.home, memory_reader=lambda: dict(mem), memory_poll=0.03)
    app = make_app(betrieb=betrieb)
    with open_client(app) as client:
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "speicher")
        r = client.patch("/api/warteschlange", json={"pausiert": True})
        assert r.status_code == 200
        mem["available"] = 30 * GB  # Speicher frei: früher startete der Auftrag jetzt trotz Pause
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "nutzer")
        import time

        time.sleep(0.3)  # mehrere Runden des Speicher-Wartens
        got = client.get(f"/api/jobs/{job['id']}").json()
        assert got["state"] == "wartet" and got["hold_kind"] == "nutzer"
        assert fake_engine.calls == []
        # Fortsetzen: jetzt läuft er
        client.patch("/api/warteschlange", json={"pausiert": False})
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig", timeout=15)
        assert len(fake_engine.calls) == 1


def test_reorder_skips_jobs_that_left_the_queue(make_app, settings):
    app = make_app()
    with open_client(app) as client:
        client.patch("/api/warteschlange", json={"pausiert": True})
        a = client.post("/api/jobs", json={**JOB, "seed": 1}).json()
        b = client.post("/api/jobs", json={**JOB, "seed": 2}).json()
        c = client.post("/api/jobs", json={**JOB, "seed": 3}).json()
        # a „startet“ (hier: abgebrochen), während jemand b und c zieht
        client.delete(f"/api/jobs/{a['id']}")
        r = client.post("/api/jobs/reihenfolge", json={"ids": [c["id"], a["id"], b["id"]]})
        assert r.status_code == 200, r.text
        assert r.json()["uebersprungen"] == [a["id"]]
        waiting = [j["id"] for j in client.get("/api/jobs").json() if j["state"] == "wartet"]
        assert waiting == [c["id"], b["id"]]
        # nur unbekannte: 404
        assert client.post("/api/jobs/reihenfolge", json={"ids": ["unbekannt", "auch-nicht"]}).status_code == 404
        client.patch("/api/warteschlange", json={"pausiert": False})


def test_heat_factor_ignores_warm_start(make_app, settings):
    app = make_app()
    studio = app.state.studio
    jobs = studio.jobs
    before = (jobs.waerme.factor, jobs.waerme.runs)
    long_run = progress_at(40, [4.0] * 40)
    long_run._enter_saving(long_run.step_started + 4.0)
    assert long_run.sampling_seconds is not None and long_run.sampling_seconds >= 120
    # Gleich nach einem anderen Render: Chip schon warm -> zählt nicht
    jobs._learn_heat({"sheet": "B-0001"}, long_run, warm_start=True)
    assert (jobs.waerme.factor, jobs.waerme.runs) == before
    # Kühler Start zählt
    jobs._learn_heat({"sheet": "B-0002"}, long_run, warm_start=False)
    assert jobs.waerme.runs == before[1] + 1
    # Ob der Chip warm startet, folgt aus dem Ende des letzten Renders
    ops = jobs.ops
    ops.last_engine_end = None
    assert jobs._warm_start() is False
    ops.last_engine_end = ops.clock() - 60
    assert jobs._warm_start() is True
    ops.last_engine_end = ops.clock() - 3600
    assert jobs._warm_start() is False
