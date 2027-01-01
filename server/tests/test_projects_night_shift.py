"""Big ideas, part 2: projects (chats, images, style, context for Qwen) and the night shift."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from studio_server.app import create_app
from studio_server.operations import KeepAwake
from studio_server.night_shift import MIN_FINAL_SCORE, parse_rating, pick_finals
from studio_server.projects import context_text, with_style
from studio_server.workbench import Holder

from conftest import quiet_betrieb, read_sse, wait_for, mode_is
from test_knowledge import FakeVisionLLM

JOB = {"prompt": "A lighthouse at dusk", "width": 1216, "height": 896}
STIL = "watercolor, soft paper texture"


def open_client(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


def projekt(client, **kw):
    r = client.post("/api/projekte", json={"name": "Hochzeit Lea", "kontext": "Hochzeit am 3. Mai in Lübeck.\nFarben: Salbei und Creme.", "stil": STIL, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def done(client, job_id):
    return wait_for(lambda: (j := client.get(f"/api/jobs/{job_id}").json())["state"] == "fertig" and j)


# ---- Projects: rules -------------------------------------------------------------------
def test_with_style_and_context_text():
    assert with_style("A cat.", "watercolor") == "A cat. watercolor"
    assert with_style("a cat, Watercolor look", "watercolor") == "a cat, Watercolor look"
    assert with_style("a cat", "") == "a cat"
    text = context_text({"name": "X", "kontext": "Hintergrund", "stil": "ink"})
    assert "Projekt „X“" in text and "Hintergrund" in text and "ink" in text


def test_projects_crud_and_validation(client, settings):
    p = projekt(client)
    assert p["id"].startswith("p-") and p["chats"] == 0 and p["bilder"] == 0
    assert "\n" in p["kontext"]  # the lines stay
    path = settings.daten_dir / "projekte.json"
    assert mode_is(path, 0o600)
    assert client.post("/api/projekte", json={"name": "hochzeit lea"}).status_code == 409
    assert client.post("/api/projekte", json={"name": "   "}).status_code == 422
    assert client.post("/api/projekte", json={"name": "X", "stil": "s" * 320}).status_code == 422
    r = client.patch(f"/api/projekte/{p['id']}", json={"name": "Hochzeit", "stil": ""})
    assert r.status_code == 200 and r.json()["name"] == "Hochzeit" and r.json()["stil"] == ""
    assert client.patch(f"/api/projekte/{p['id']}", json={}).status_code == 422
    assert [x["name"] for x in client.get("/api/projekte").json()["projekte"]] == ["Hochzeit"]
    assert client.delete(f"/api/projekte/{p['id']}").status_code == 204
    assert client.get(f"/api/projekte/{p['id']}").status_code == 404
    assert client.get("/api/projekte").json()["projekte"] == []
    trash = json.loads((settings.daten_dir / "projekte-papierkorb.json").read_text())
    assert trash[0]["name"] == "Hochzeit" and trash[0]["deleted_at"]


def test_project_chat_gives_qwen_the_context(client, fake_llm):
    p = projekt(client)
    assert client.post("/api/chats", json={"projekt_id": "p-0000000000"}).status_code == 422
    chat = client.post("/api/chats", json={"projekt_id": p["id"]}).json()
    assert chat["projekt_id"] == p["id"]
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Ideen für die Tischkarten?"}) as r:
        read_sse(r)
    system = fake_llm.messages[-1][0]
    assert system["role"] == "system"
    assert "Projekt „Hochzeit Lea“" in system["content"] and "Salbei und Creme" in system["content"]
    assert STIL in system["content"]
    listed = next(c for c in client.get("/api/chats").json() if c["id"] == chat["id"])
    assert listed["projekt_id"] == p["id"]
    assert client.get(f"/api/projekte/{p['id']}").json()["chats"] == 1
    # take out of the project: no context any more
    r = client.patch(f"/api/chats/{chat['id']}", json={"projekt_id": None})
    assert r.status_code == 200 and "projekt_id" not in r.json()
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Und jetzt?"}) as r:
        read_sse(r)
    assert "Hochzeit Lea" not in fake_llm.messages[-1][0]["content"]


def test_project_context_changes_the_cache_key_only_with_a_project(settings):
    from studio_server.chat_context import ChatContext

    ctx = ChatContext(settings.daten_dir)
    plain_text, plain_key = ctx.build({"id": "x"})
    ctx.project_for = lambda chat: None
    assert ctx.build({"id": "x"}) == (plain_text, plain_key)
    ctx.project_for = lambda chat: {"name": "A", "kontext": "k", "stil": ""}
    text, key = ctx.build({"id": "x"})
    assert key != plain_key and "Projekt „A“" in text


def test_project_jobs_get_the_style_and_images_the_project(client):
    p = projekt(client)
    job = client.post("/api/jobs", json={**JOB, "projekt_id": p["id"]}).json()
    assert job["prompt"] == f"A lighthouse at dusk. {STIL}" and job["prompt_raw"] == "A lighthouse at dusk"
    assert job["projekt_id"] == p["id"] and job["projekt_stil"] == STIL
    finished = done(client, job["id"])
    image = client.get(f"/api/images/{finished['image_id']}").json()
    assert image["projekt_id"] == p["id"] and image["prompt_raw"] == "A lighthouse at dusk"
    other = done(client, client.post("/api/jobs", json=JOB).json()["id"])
    # gallery by project, counts only for the project
    page = client.get("/api/images", params={"projekt": p["id"]}).json()
    assert [i["id"] for i in page["items"]] == [finished["image_id"]]
    assert page["counts"]["alle"] == 1 and page["total_all"] == 2
    assert client.get("/api/images").json()["counts"]["alle"] == 2
    # Again keeps project and style (prompt as typed + current style)
    stopped = client.post("/api/jobs", json={**JOB, "projekt_id": p["id"]}).json()
    client.delete(f"/api/jobs/{stopped['id']}")
    again = client.post(f"/api/jobs/{stopped['id']}/erneut").json()
    assert again["projekt_id"] == p["id"] and again["prompt"].endswith(STIL) and again["prompt"].count(STIL) == 1
    # variants carry the project too
    vs = client.post("/api/jobs/varianten", json={**JOB, "projekt_id": p["id"], "anzahl": 2}).json()["jobs"]
    assert all(v["projekt_id"] == p["id"] and v["prompt"].endswith(STIL) for v in vs)
    assert client.post("/api/jobs", json={**JOB, "projekt_id": "p-ffffffffff"}).status_code == 422
    del other


def test_assign_chats_and_images_to_a_project(client):
    p = projekt(client)
    chat = client.post("/api/chats").json()
    image_id = done(client, client.post("/api/jobs", json=JOB).json()["id"])["image_id"]
    r = client.post("/api/projekte/zuordnen", json={"projekt_id": p["id"], "chat_ids": [chat["id"]], "image_ids": [image_id, "nope"]})
    assert r.status_code == 200, r.text
    assert r.json()["chats"] == [chat["id"]] and r.json()["images"] == [image_id]
    view = client.get(f"/api/projekte/{p['id']}").json()
    assert view["chats"] == 1 and view["bilder"] == 1
    assert client.get(f"/api/images/{image_id}").json()["projekt_id"] == p["id"]
    # take out
    r = client.post("/api/projekte/zuordnen", json={"projekt_id": None, "image_ids": [image_id]})
    assert r.status_code == 200 and "projekt_id" not in client.get(f"/api/images/{image_id}").json()
    assert client.post("/api/projekte/zuordnen", json={"projekt_id": p["id"]}).status_code == 422
    assert client.post("/api/projekte/zuordnen", json={"projekt_id": "p-1111111111", "chat_ids": [chat["id"]]}).status_code == 422
    assert client.post("/api/projekte/zuordnen", json={"projekt_id": p["id"], "chat_ids": ["0" * 32]}).status_code == 404
    # a deleted project: the chat stays, without context
    client.delete(f"/api/projekte/{p['id']}")
    assert client.get(f"/api/chats/{chat['id']}").status_code == 200


def test_prompt_helper_gets_the_project(client, fake_llm):
    p = projekt(client)
    fake_llm.script = ["A sage green table card"]
    with client.stream("POST", "/api/prompt-helper", json={"idea": "Tischkarte", "projekt_id": p["id"]}) as r:
        read_sse(r)
    user = fake_llm.messages[-1][-1]["content"]
    assert "Hochzeit Lea" in user and STIL in user and user.endswith("Idee: Tischkarte")


# ---- Night shift: rules ----------------------------------------------------------------
def test_parse_rating_variants():
    assert parse_rating('{"punkte": 8, "grund": "Schrift stimmt."}') == (8, "Schrift stimmt.")
    assert parse_rating('```json\n{"punkte": "7", "grund": "ok"}\n```') == (7, "ok")
    assert parse_rating("Ich gebe 6/10, die Hände sind verzogen.")[0] == 6
    assert parse_rating('{"punkte": 12}')[0] is None
    assert parse_rating("kein Urteil")[0] is None
    assert parse_rating('{"punkte": 1e999, "grund": "x"}') == (None, "x")
    assert parse_rating('{"a":' * 5000 + "1" + "}" * 5000)[0] is None


def test_pick_finals_spreads_over_prompts_and_needs_min_score():
    drafts = [
        {"nummer": 1, "prompt_index": 0, "image_id": "a", "punkte": 9},
        {"nummer": 2, "prompt_index": 0, "image_id": "b", "punkte": 8},
        {"nummer": 3, "prompt_index": 0, "image_id": "c", "punkte": 8},
        {"nummer": 4, "prompt_index": 1, "image_id": "d", "punkte": 6},
        {"nummer": 5, "prompt_index": 1, "image_id": "e", "punkte": MIN_FINAL_SCORE - 1},
        {"nummer": 6, "prompt_index": 2, "image_id": None, "punkte": None},
    ]
    assert [d["nummer"] for d in pick_finals(drafts, 3)] == [1, 4, 2]
    assert [d["nummer"] for d in pick_finals(drafts, 1)] == [1]
    assert pick_finals([{"nummer": 1, "prompt_index": 0, "image_id": "x", "punkte": 2}], 3) == []


# ---- Night shift: flow ----------------------------------------------------------------
@pytest.fixture
def night_app(settings, log, fake_engine):
    def factory(vision=True, **kw):
        llm = FakeVisionLLM(log) if vision else None
        if llm is None:
            from conftest import FakeLLM

            llm = FakeLLM(log)
        kw.setdefault("retry_seconds", 0.05)
        kw.setdefault("tick_seconds", 0.05)
        kw.setdefault("betrieb", quiet_betrieb(settings.home, cooldown_seconds=0))
        kw.setdefault("keep_awake", KeepAwake(enabled=False))
        kw.setdefault("engine", fake_engine.make(settings.arbeit_dir))
        app = create_app(settings, llm_backend=llm, **kw)
        app.llm = llm  # type: ignore[attr-defined]
        return app

    return factory


def nacht(client, **kw):
    body = {"prompts": [{"prompt": "A red fox", "anzahl": 2}, {"prompt": "A blue owl", "anzahl": 2}],
            "start": "netzteil", "finals": 3, "format": "quadrat", **kw}
    r = client.post("/api/nachtschicht", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def phase(client, ns_id):
    return client.get(f"/api/nachtschicht/{ns_id}").json()["phase"]


def test_night_shift_renders_rates_and_picks_the_best(night_app, settings):
    app = night_app()
    scores = iter(["8", "6", "9", "7"])

    def stream(prompt, max_tokens, **opts):
        app.llm.script = ['{"punkte": ', next(scores), ', "grund": "Klare Formen."}']
        return type(app.llm).__mro__[1].stream(app.llm, prompt, max_tokens, **opts)

    app.llm.stream = stream  # type: ignore[method-assign]
    with open_client(app) as client:
        p = projekt(client)
        ns = nacht(client, projekt_id=p["id"])
        assert ns["phase"] == "geplant" and len(ns["entwuerfe"]) == 4
        jobs = [client.get(f"/api/jobs/{d['job_id']}").json() for d in ns["entwuerfe"]]
        assert all(j["spaeter"] == "netzteil" and j["nachtschicht_id"] == ns["id"] for j in jobs)
        assert all(j["projekt_id"] == p["id"] and j["prompt"].endswith(STIL) for j in jobs)
        assert len({j["seed"] for j in jobs}) == 4 and len({j["group"] for j in jobs}) == 2
        # a second night shift at the same time is not possible
        assert client.post("/api/nachtschicht", json={"prompts": [{"prompt": "x"}]}).status_code == 409
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert view["zahlen"]["bewertet"] == 4 and view["zahlen"]["auswahl"] == 3
        # picks spread out: the best of each prompt (9 owl, 8 fox), then the next best (7)
        picked = [d for d in view["entwuerfe"] if d.get("auswahl")]
        assert sorted(d["punkte"] for d in picked) == [7, 8, 9]
        assert all(d["image"]["nachtschicht_id"] == ns["id"] and d["image"]["projekt_id"] == p["id"] for d in picked)
        # nothing is rendered a second time
        assert view["finals_auftraege"] == [] and client.get("/api/images").json()["total_all"] == 4
        assert view["hinweis"] is None and view["finished_at"] and view["gesehen"] is False
        # Qwen saw every image in image mode
        assert "llm.load.vision" in app.llm.log
        assert sum(1 for c in app.llm.calls if c.get("images")) == 4
        assert mode_is(settings.daten_dir / "nachtschicht" / f"{ns['id']}.json", 0o600)
        # saw the overview
        r = client.patch(f"/api/nachtschicht/{ns['id']}", json={"gesehen": True})
        assert r.json()["gesehen"] is True
        listed = client.get("/api/nachtschicht").json()
        assert listed["aktiv"] is None and listed["nachtschichten"][0]["cover"]
        assert client.delete(f"/api/nachtschicht/{ns['id']}").status_code == 204


def test_night_shift_without_vision_picks_nothing(night_app):
    app = night_app(vision=False)
    with open_client(app) as client:
        ns = nacht(client, prompts=[{"prompt": "A red fox", "anzahl": 2}])
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert view["zahlen"]["fertig"] == 2 and view["finals_auftraege"] == []
        assert "keine Bewertung" in view["hinweis"] and view["bewertung"]["modus"] == "keine"


def test_a_night_shift_of_an_older_version_that_rendered_finals_ends_cleanly(night_app, settings):
    app = night_app()
    with open_client(app) as client:
        ns = nacht(client, prompts=[{"prompt": "A red fox", "anzahl": 1}], finals=0)
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        api = app.state.studio.nachtschicht
        old = api.store.get(ns["id"])
        old.update(phase="finals", finished_at=None, final_auftraege=[{"nummer": 1, "job_id": "j-gone", "state": "wartet"}])
        api.store.save(old)
        api.wake()
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert view["phase"] == "fertig" and len(view["finals_auftraege"]) == 1


def test_night_shift_unreadable_ratings_end_without_a_pick(night_app):
    app = night_app()
    app.llm.script = ["Schönes Bild!"]
    with open_client(app) as client:
        ns = nacht(client, prompts=[{"prompt": "A red fox", "anzahl": 2}])
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert view["finals_auftraege"] == [] and "nicht bewerten" in view["hinweis"]
        assert all(d["bewertung_fehler"] for d in view["entwuerfe"])


def test_night_shift_low_scores_pick_nothing(night_app):
    app = night_app()
    app.llm.script = ['{"punkte": 3, "grund": "Schrift falsch."}']
    with open_client(app) as client:
        ns = nacht(client, prompts=[{"prompt": "A sign that says \"OPEN\"", "anzahl": 2}])
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert view["finals_auftraege"] == [] and f"{MIN_FINAL_SCORE} oder mehr Punkte" in view["hinweis"]
        assert {d["grund"] for d in view["entwuerfe"]} == {"Schrift falsch."}


def test_night_shift_waits_for_the_night_and_can_start_now_or_cancel(night_app, settings):
    from datetime import datetime

    betrieb = quiet_betrieb(settings.home, cooldown_seconds=0, now=lambda: datetime(2026, 12, 16, 14, 0))
    app = night_app(betrieb=betrieb)
    with open_client(app) as client:
        ns = nacht(client, start="nacht", prompts=[{"prompt": "A red fox", "anzahl": 3}])
        first = ns["entwuerfe"][0]["job_id"]
        wait_for(lambda: client.get(f"/api/jobs/{first}").json()["hold_kind"] == "spaeter")
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert view["phase"] == "geplant" and "Nacht" in view["hinweis"] and view["restdauer_sekunden"] > 0
        # Render now: drafts run at once (on the power supply)
        r = client.post(f"/api/nachtschicht/{ns['id']}/jetzt")
        assert r.status_code == 200 and r.json()["start"] == "netzteil"
        assert client.get(f"/api/jobs/{first}").json()["spaeter"] == "netzteil"
        # Cancel: waiting jobs are gone, phase cancelled
        r = client.post(f"/api/nachtschicht/{ns['id']}/abbrechen")
        assert r.status_code == 200 and r.json()["phase"] == "abgebrochen"
        wait_for(lambda: all(client.get(f"/api/jobs/{d['job_id']}").json()["state"] in ("abgebrochen", "fertig")
                             for d in ns["entwuerfe"]))
        assert client.post(f"/api/nachtschicht/{ns['id']}/abbrechen").status_code == 409
        # afterwards a new one works
        assert client.post("/api/nachtschicht", json={"prompts": [{"prompt": "x", "anzahl": 1}], "start": "nacht"}).status_code == 201


def test_undo_of_cancel_all_brings_a_night_shift_back(night_app, settings):
    """The images of a night shift that wait are among those "Cancel all" takes out of the queue."""
    from datetime import datetime

    app = night_app(betrieb=quiet_betrieb(settings.home, cooldown_seconds=0, now=lambda: datetime(2026, 12, 16, 14, 0)))
    app.llm.script = ['{"punkte": 8, "grund": "Gut."}']
    with open_client(app) as client:
        ns = nacht(client, start="nacht", prompts=[{"prompt": "A red fox", "anzahl": 3}])
        ids = [d["job_id"] for d in ns["entwuerfe"]]
        # one of three: the night shift still waits for the night
        assert client.delete(f"/api/jobs/{ids[0]}").status_code == 200
        client.portal.call(app.state.studio.nachtschicht.step)
        assert phase(client, ns["id"]) == "geplant"
        assert client.post("/api/jobs/abbrechen", json={"ids": ids}).json()["ids"] == ids[1:]
        wait_for(lambda: phase(client, ns["id"]) == "abgebrochen")
        assert "abgebrochen" in client.get(f"/api/nachtschicht/{ns['id']}").json()["hinweis"]
        client.post("/api/jobs/zuruecklegen", json={"ids": ids})
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert view["phase"] == "geplant" and view["finished_at"] is None and {d["state"] for d in view["entwuerfe"]} == {"wartet"}
        # one image is made and rated, the others are cancelled: that ends it, and "Undo" goes on again
        client.patch("/api/warteschlange", json={"pausiert": True})
        client.post(f"/api/nachtschicht/{ns['id']}/jetzt")
        client.post("/api/jobs/abbrechen", json={"ids": ids[1:]})
        client.patch("/api/warteschlange", json={"pausiert": False})
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        assert client.get(f"/api/nachtschicht/{ns['id']}").json()["zahlen"]["auswahl"] == 1
        client.post("/api/jobs/zuruecklegen", json={"ids": ids[1:]})
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert view["phase"] in ("entwuerfe", "bewerten") and view["zahlen"]["auswahl"] == 0
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        numbers = client.get(f"/api/nachtschicht/{ns['id']}").json()["zahlen"]
        assert numbers["bewertet"] == numbers["auswahl"] == 3


def test_night_shift_validation_and_estimate(night_app):
    app = night_app()
    with open_client(app) as client:
        too_many = {"prompts": [{"prompt": f"p{i}", "anzahl": 12} for i in range(5)]}
        r = client.post("/api/nachtschicht", json=too_many)
        assert r.status_code == 422 and "48" in r.json()["detail"]
        assert client.post("/api/nachtschicht", json={"prompts": [{"prompt": "  "}]}).status_code == 422
        assert client.post("/api/nachtschicht", json={"prompts": [{"prompt": "x"}], "finals": 4}).status_code == 422
        assert client.post("/api/nachtschicht", json={"prompts": [{"prompt": "x"}], "start": "morgen"}).status_code == 422
        assert client.post("/api/nachtschicht", json={"prompts": [{"prompt": "x"}], "format": "riesig"}).status_code == 422
        assert client.post("/api/nachtschicht", json={"prompts": [{"prompt": "x"}], "projekt_id": "p-0000000000"}).status_code == 422
        est = client.get("/api/nachtschicht/schaetzung", params={"entwuerfe": 10, "finals": 3, "format": "quer"}).json()
        assert est["sekunden"] > 10 * est["entwurf_sekunden"] and est["bewerten"] is True


def test_drafts_and_rating_wait_for_power(night_app, settings):
    power = {"source": "akku", "percent": 80, "charging": False, "has_battery": True}
    betrieb = quiet_betrieb(settings.home, cooldown_seconds=0, power_reader=lambda: dict(power))
    app = night_app(betrieb=betrieb)
    with open_client(app) as client:
        studio = app.state.studio
        ns = nacht(client, prompts=[{"prompt": "A red fox", "anzahl": 1}])
        first = ns["entwuerfe"][0]["job_id"]
        wait_for(lambda: client.get(f"/api/jobs/{first}").json()["hold_kind"] == "spaeter")
        assert "Netzteil" in client.get(f"/api/nachtschicht/{ns['id']}").json()["hinweis"]
        # Rating: also only on the power supply
        assert "Netzteil" in studio.nachtschicht._rate_gate()
        power["source"] = "netzteil"
        studio.betrieb.refresh()
        assert studio.nachtschicht._rate_gate() is None


def test_rating_waits_for_a_paused_queue_and_follows_the_policy(night_app, monkeypatch):
    from studio_server import enterprise

    app = night_app()
    with open_client(app) as client:
        gate = app.state.studio.nachtschicht._rate_gate
        assert gate() is None
        client.patch("/api/warteschlange", json={"pausiert": True})
        assert "pausiert" in gate()
        client.patch("/api/warteschlange", json={"pausiert": False})
        assert gate() is None
        monkeypatch.setattr(enterprise, "tool_allowed", lambda name: name != "image")
        assert gate()


# ---- Review-Korrekturen ------------------------------------------------------------------
GB = 1024**3


def test_rating_waits_for_memory_before_loading_qwen(night_app, settings, monkeypatch):
    from studio_server import night_shift

    monkeypatch.setattr(night_shift, "POLL_SECONDS", 0.1)
    memory = {"available": 12 * GB, "total": 32 * GB, "pressure": "normal", "swap_used": 0}
    betrieb = quiet_betrieb(settings.home, cooldown_seconds=0, memory_reader=lambda: dict(memory))
    app = night_app(betrieb=betrieb)
    app.llm.script = ['{"punkte": 8, "grund": "Gut."}']
    with open_client(app) as client:
        ns = nacht(client, prompts=[{"prompt": "A red fox", "anzahl": 1}], finals=1)
        # drafts need 10 GB and run; Qwen waits
        wait_for(lambda: client.get(f"/api/nachtschicht/{ns['id']}").json()["phase"] == "bewerten", timeout=20)
        wait_for(lambda: "Arbeitsspeicher" in (client.get(f"/api/nachtschicht/{ns['id']}").json()["hinweis"] or ""))
        assert "llm.load.vision" not in app.llm.log
        memory["pressure"] = "kritisch"
        memory["available"] = 30 * GB
        assert "kritisch" in app.state.studio.nachtschicht._rate_gate()
        memory["pressure"] = "normal"
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        assert "llm.load.vision" in app.llm.log


def test_cancel_during_rating_picks_nothing(night_app):
    app = night_app()
    app.llm.script = ['{"punkte": ', "9", ', "grund": "Schön."}']
    app.llm.token_delay = 0.3
    with open_client(app) as client:
        studio = app.state.studio
        ns = nacht(client, prompts=[{"prompt": "A red fox", "anzahl": 2}], finals=2)
        wait_for(lambda: studio.nachtschicht.rating.get(ns["id"]) is not None, timeout=20)
        r = client.post(f"/api/nachtschicht/{ns['id']}/abbrechen")
        assert r.status_code == 200 and r.json()["phase"] == "abgebrochen"
        app.llm.token_delay = 0
        wait_for(lambda: not studio.nachtschicht.rating, timeout=10)
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert view["phase"] == "abgebrochen" and view["finals_auftraege"] == []
        jobs = client.get("/api/jobs").json()
        assert len([j for j in jobs if j.get("nachtschicht_id") == ns["id"]]) == 2 and not view["zahlen"]["auswahl"]


def rating_app(night_app, settings, memory, **kw):
    """A night shift whose rating depends on `memory`; `clock[0]` is the time it waits by."""
    clock = [1000.0]
    betrieb = quiet_betrieb(settings.home, cooldown_seconds=0, memory_reader=lambda: dict(memory), clock=lambda: clock[0], **kw)
    return night_app(betrieb=betrieb), clock


@pytest.mark.parametrize("free, starts", [(17, True), (9, False)])
def test_the_rating_needs_what_the_chosen_chat_model_needs(night_app, settings, free, starts):
    memory = {"available": free * GB, "total": 32 * GB, "pressure": "normal", "swap_used": 0}
    app, _clock = rating_app(night_app, settings, memory)
    with open_client(app):
        studio = app.state.studio
        gate = studio.nachtschicht._rate_gate
        studio.models.active_chat = "qwen3.6-35b-a3b-mlx"  # a Mac with 32 GB never has 24 GB free
        assert (gate() is None) is starts
        # small models that go before the chat model loads count as free
        studio.helper.backend = SimpleNamespace(memory_bytes=6 * GB, loaded=True, unload=lambda: None)
        assert gate() is None
        studio.helper.backend.loaded = False
        # and a small chat model needs little
        studio.models.active_chat = "qwen3.5-4b-gguf"
        assert gate() is None


def test_a_night_shift_ends_without_the_rating_when_the_memory_never_comes(night_app, settings, monkeypatch):
    from studio_server import night_shift

    monkeypatch.setattr(night_shift, "POLL_SECONDS", 0.05)
    memory = {"available": 12 * GB, "total": 32 * GB, "pressure": "normal", "swap_used": 0}
    app, clock = rating_app(night_app, settings, memory)
    with open_client(app) as client:
        ns = nacht(client, prompts=[{"prompt": "A red fox", "anzahl": 2}], finals=1)
        wait_for(lambda: "Bewertung" in (client.get(f"/api/nachtschicht/{ns['id']}").json()["hinweis"] or ""), timeout=20)
        clock[0] += 590
        app.state.studio.nachtschicht.wake()
        time.sleep(0.3)
        assert phase(client, ns["id"]) == "bewerten"
        clock[0] += 20
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert "10 Minuten" in view["hinweis"] and "16 GB" in view["hinweis"] and view["bewertung"] == {"modus": "fehler"}
        assert view["zahlen"]["fertig"] == 2 and not view["zahlen"]["auswahl"] and "llm.load.vision" not in app.llm.log


def test_a_night_shift_keeps_the_ratings_it_has_when_the_memory_goes(night_app, settings, monkeypatch):
    from studio_server import night_shift

    monkeypatch.setattr(night_shift, "POLL_SECONDS", 0.05)
    memory = {"available": 20 * GB, "total": 32 * GB, "pressure": "normal", "swap_used": 0}
    app, clock = rating_app(night_app, settings, memory)
    app.llm.script = ['{"punkte": 8, "grund": "Gut."}']
    with open_client(app) as client:
        shift = app.state.studio.nachtschicht
        ask = shift._ask

        async def once(*args):
            answer = await ask(*args)
            await app.state.studio.llm.unload()
            memory["available"] = 5 * GB
            return answer

        shift._ask = once
        ns = nacht(client, prompts=[{"prompt": "A red fox", "anzahl": 2}], finals=2)
        wait_for(lambda: client.get(f"/api/nachtschicht/{ns['id']}").json()["zahlen"]["bewertet"] == 1, timeout=20)
        wait_for(lambda: shift._no_memory_since is not None)
        clock[0] += 601
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        view = client.get(f"/api/nachtschicht/{ns['id']}").json()
        assert view["zahlen"]["auswahl"] == 1 and "bewertet: 1" in view["hinweis"]


def test_a_clip_that_has_the_memory_does_not_end_the_wait_for_it(night_app, settings):
    memory = {"available": 3 * GB, "total": 32 * GB, "pressure": "normal", "swap_used": 0}
    app, clock = rating_app(night_app, settings, memory)
    with open_client(app):
        studio = app.state.studio
        shift = studio.nachtschicht
        assert "Arbeitsspeicher" in shift._rate_gate() and shift._no_memory_since == clock[0]
        studio.workbench.holder = Holder("bild", "Wan")
        assert "eigenen Aufträge" in shift._rate_gate() and shift._no_memory_since is None
        studio.workbench.holder = None


def test_the_note_about_waiting_goes_when_the_wait_is_over(night_app, settings, monkeypatch):
    from studio_server import night_shift

    monkeypatch.setattr(night_shift, "POLL_SECONDS", 0.05)
    memory = {"available": 12 * GB, "total": 32 * GB, "pressure": "normal", "swap_used": 0}
    app, _clock = rating_app(night_app, settings, memory)
    app.llm.script = ['{"punkte": ', "9", ', "grund": "Schön."}']
    with open_client(app) as client:
        shift = app.state.studio.nachtschicht
        ns = nacht(client, prompts=[{"prompt": "A red fox", "anzahl": 2}], finals=1)
        note = lambda: client.get(f"/api/nachtschicht/{ns['id']}").json()["hinweis"]  # noqa: E731
        wait_for(lambda: "Bewertung" in (note() or ""), timeout=20)
        app.llm.token_delay = 0.4
        memory["available"] = 30 * GB
        wait_for(lambda: shift.rating.get(ns["id"]) is not None, timeout=20)
        assert note() is None
        app.llm.token_delay = 0
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        assert note() is None


def test_a_picture_that_is_gone_is_written_down_after_another_one_was_rated(night_app):
    app = night_app()
    app.llm.script = ['{"punkte": 8, "grund": "Gut."}']
    with open_client(app) as client:
        studio = app.state.studio
        shift = studio.nachtschicht
        ask = shift._ask

        async def and_lose_the_next(ns_id, messages):
            second = shift.store.get(ns_id)["entwuerfe"][1]["image_id"]
            studio.images.media_path(studio.images.get(second)["file"]).unlink()
            return await ask(ns_id, messages)

        shift._ask = and_lose_the_next
        ns = nacht(client, prompts=[{"prompt": "A red fox", "anzahl": 2}], finals=1)
        wait_for(lambda: phase(client, ns["id"]) == "fertig", timeout=20)
        first, second = shift.store.get(ns["id"])["entwuerfe"]
        assert first["punkte"] == 8 and "Galerie" in second["bewertung_fehler"]
