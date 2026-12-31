"""English and German texts of the image queue, engine, operations and the big features.

Covers the catalogs of jobs, engine, engine_check, bildwerk, betrieb, integrity, export,
nachtschicht, storyboard, projekte and big_ideas_api: HTTP details follow the request language,
background texts the stored setting, and prompts whose output the person sees ask for that
language.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studio_server import preferences, i18n
from studio_server.app import create_app
from studio_server.operations import KeepAwake
from studio_server.config import load_settings
from studio_server.engine import EngineStatus, _error_message, _model_problem
from studio_server.engine_check import stored_language, verdict_text
from studio_server.export import chat_markdown, iter_export
from studio_server.integrity import ModelManifest
from studio_server.night_shift import parse_rating, rate_messages
from studio_server.projects import context_text, helper_context
from studio_server.storyboard import parse_plan, plan_messages

from conftest import quiet_betrieb


@pytest.fixture
def english(monkeypatch):
    """A fresh install speaks English (undoes the German test default of conftest)."""
    monkeypatch.setattr(preferences, "DEFAULTS", {**preferences.DEFAULTS, "language": "en"})
    i18n.set_fallback(None)


@pytest.fixture
def en_client(english, tmp_path: Path, fake_llm, fake_engine):
    settings = load_settings(
        home=tmp_path / "home",
        model_dir=tmp_path / "modell",
        engine_bin=tmp_path / "fake" / "engine" / "draw-things-cli",
        engine_models_dir=tmp_path / "fake" / "models",
        host="127.0.0.1",
        port=8790,
        static_dir=tmp_path / "static",
        llm_idle_minutes=15.0,
    )
    app = create_app(settings, llm_backend=fake_llm, retry_seconds=0.05, tick_seconds=0.05,
                     betrieb=quiet_betrieb(settings.home), keep_awake=KeepAwake(enabled=False),
                     engine=fake_engine.make(settings.work_dir))
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        yield c


# ---- HTTP details follow the request language ---------------------------------------------
def test_job_errors_in_request_language(en_client):
    r = en_client.delete("/api/jobs/does-not-exist")
    assert r.status_code == 404 and r.json()["detail"] == "Job not found."
    r = en_client.delete("/api/jobs/does-not-exist", headers={"X-Cloudfree-Lang": "de"})
    assert r.json()["detail"] == "Auftrag nicht gefunden."
    r = en_client.post("/api/jobs", json={"prompt": "a cat", "art": "verfeinern"})
    assert r.status_code == 410 and r.json()["detail"].startswith("The second, finer image no longer exists")


def test_feature_errors_in_request_language(en_client):
    cases = [
        ("/api/nachtschicht/ns-000000000000", "This night shift does not exist (anymore).",
         "Diese Nachtschicht gibt es nicht (mehr)."),
        ("/api/storyboards/sb-000000000000", "This storyboard does not exist (anymore).",
         "Dieses Storyboard gibt es nicht (mehr)."),
        ("/api/projekte/p-0000000000", "This project does not exist (anymore).",
         "Dieses Projekt gibt es nicht (mehr)."),
    ]
    for url, en, de in cases:
        assert en_client.get(url).json()["detail"] == en, url
        assert en_client.get(url, headers={"X-Cloudfree-Lang": "de"}).json()["detail"] == de, url
    r = en_client.post("/api/storyboards", json={"geschichte": "x", "anzahl": 1})
    assert r.status_code == 422 and r.json()["detail"] == "A storyboard has 2 to 12 images."


def test_queue_pause_reason_in_both_languages(en_client):
    # Pause first: otherwise a fast tick can start the job before the pause (flaky on slow runners)
    en_client.patch("/api/warteschlange", json={"pausiert": True})
    en_client.post("/api/jobs", json={"prompt": "a cat"})
    holds = [j.get("hold") for j in en_client.get("/api/jobs").json() if j["state"] == "wartet"]
    assert holds and holds[0].startswith("Paused: you stopped the queue.")
    en_client.patch("/api/warteschlange", json={"pausiert": False})


# ---- Engine ----------------------------------------------------------------------------------
def test_engine_texts_follow_the_language(english, tmp_path: Path):
    missing = tmp_path / "model.ckpt"
    assert _model_problem(missing, 10) == "model.ckpt is missing."
    status = EngineStatus(ready=False, problems={"qwen_image_2.1_turbo_i8x.ckpt": "x is missing."})
    assert status.blocking("entwurf") == "Image engine not ready – x is missing."
    assert _error_message(139, []) == "The image engine crashed (SIGSEGV)."
    assert _error_message(1, ["Error: boom"]) == "The image engine reports an error (code 1): boom"
    assert _error_message(1, []) == "The image engine reports an error (code 1)."
    with i18n.use_lang("de"):
        assert _model_problem(missing, 10) == "model.ckpt fehlt."
        assert _error_message(1, []) == "Die Bild-Engine meldet einen Fehler (Code 1)."


def test_engine_check_cli_texts(english, tmp_path: Path):
    assert verdict_text("rauschen") == "within noise"
    assert i18n.msg("enginecheck.verdict.rauschen", "de") == "im Rauschen"
    home = tmp_path / "home"
    assert stored_language(home) == "en"  # nothing stored yet
    (home / "daten").mkdir(parents=True)
    (home / "daten" / "einstellungen.json").write_text(json.dumps({"language": "de"}))
    assert stored_language(home) == "de"


# ---- Operations (betrieb) ---------------------------------------------------------------------
def test_operation_gates_use_the_language_and_its_decimal_separator(english, tmp_path: Path):
    ops = quiet_betrieb(tmp_path)
    ops.disk = {"free": 1.5e9, "total": 100e9}
    ops.disk_min_free = 2e9
    kind, text = ops.queue_gate()
    assert kind == "platz"
    assert text == "Not enough storage: 1.5 GB free, at least 2.0 GB needed. Free up some space, then it continues."
    with i18n.use_lang("de"):
        assert ops.queue_gate()[1].startswith("Zu wenig Speicherplatz: 1,5 GB frei")
    assert ops.later_gate("netzteil", others_waiting=True) == (
        "spaeter", "Render later: starts when the other jobs are finished.")


# ---- Integrity -----------------------------------------------------------------------------------
def test_integrity_findings_are_codes_translated_in_the_view(english, tmp_path: Path):
    models = tmp_path / "modelle"
    models.mkdir()
    weight = models / "a.ckpt"
    weight.write_bytes(b"A" * 100)
    manifest = ModelManifest(tmp_path / "manifest.json", [models], base=tmp_path)
    manifest.entries = {"modelle/a.ckpt": {"size": 1, "mtime_ns": 0, "sha256": "0" * 64}}
    manifest.quick_check()
    assert manifest.problems == {"modelle/a.ckpt": "size"}
    assert manifest.view()["problems"] == [{"file": "modelle/a.ckpt", "problem": "size differs"}]
    with i18n.use_lang("de"):
        assert manifest.view()["problems"][0]["problem"] == "Größe weicht ab"


# ---- Export -------------------------------------------------------------------------------------
CHAT = {
    "title": "Rent",
    "summary": "Short.",
    "messages": [
        {"role": "user", "content": "Hi", "documents": [{"name": "lease.pdf", "kind": "pdf", "pages_total": 1}],
         "images": [{"name": "a.png"}, {"name": "b.png"}]},
        {"role": "assistant", "content": "Hello", "interrupted": True},
    ],
}


def test_chat_markdown_labels_follow_the_language(english):
    md = chat_markdown(CHAT)
    assert "> Continues “an earlier chat”. Summary:" in md
    assert "## You" in md and "_Attached: lease.pdf (1 page)_" in md
    assert "_Images: a.png, b.png_" in md and "_(Stopped)_" in md
    de = chat_markdown(CHAT, "de")
    assert "## Du" in de and "_Angehängt: lease.pdf (1 Seite)_" in de and "_Bilder: a.png, b.png_" in de
    assert "Hi" in de and "Hello" in de  # what was written stays as it is
    # an answer stored without its model (before 3.0) is "Answer", never a guessed name
    assert "## Answer" in md and "## Antwort" in de


def test_export_readme_and_folder_follow_the_language(english):
    zf = zipfile.ZipFile(io.BytesIO(b"".join(iter_export(chats=None, images=None))))
    assert "README.txt" in zf.namelist()
    readme = zf.read("README.txt").decode()
    assert readme.startswith("Cloudfree Studio export from") and "images/*.png" in readme
    zf = zipfile.ZipFile(io.BytesIO(b"".join(iter_export(chats=None, images=None, lang="de"))))
    assert "LIESMICH.txt" in zf.namelist() and "bilder/*.png" in zf.read("LIESMICH.txt").decode()


# ---- Prompts whose output the person sees ----------------------------------------------------------
def test_nightshift_rating_asks_for_the_ui_language(english):
    system = rate_messages("a cat", "/x.png")[0]["content"]
    assert '"reason": "one short English sentence"' in system
    assert "deutscher Satz" in rate_messages("a cat", "/x.png", "de")[0]["content"]
    assert rate_messages("a cat", "/x.png")[1]["content"].endswith("Rate this image.")
    assert parse_rating('{"score": 8, "reason": "Sharp and clean."}') == (8, "Sharp and clean.")
    assert parse_rating("I give it 7 out of 10.")[0] == 7
    assert parse_rating('{"punkte": 6, "grund": "Gut."}') == (6, "Gut.")


def test_storyboard_plan_asks_for_the_ui_language(english):
    sb = {"anzahl": 3, "format": "breit", "stil": "ink", "geschichte": "A fox."}
    system, user = plan_messages(sb)
    assert "short English title" in system["content"]
    assert user["content"].startswith("Plan exactly 3 shots for this story.") and "Story:\nA fox." in user["content"]
    assert "kurzer deutscher Titel" in plan_messages(sb, "de")[0]["content"]
    title, shots = parse_plan('{"title": "Fox", "shots": [{"title": "Start", "description": "A fox.", "prompt": "a fox"}]}')
    assert title == "Fox" and shots[0]["titel"] == "Start" and shots[0]["beschreibung"] == "A fox."
    with pytest.raises(ValueError, match="Try “Plan again”"):
        parse_plan("no plan here")


def test_project_context_follows_the_language(english):
    projekt = {"name": "X", "kontext": "Background", "stil": "ink"}
    assert context_text(projekt).startswith("This chat belongs to the project “X”.")
    assert "Projekt „X“" in context_text(projekt, "de")
    assert helper_context(projekt) == ("Project “X”.\nBackground: Background\n"
                                       "Image style of the project (work it into the prompt): ink")


def test_ops_catalog_is_complete():
    prefixes = ("jobs.", "engine.", "enginecheck.", "bildwerk.", "betrieb.", "integrity.", "export.",
                "nightshift.", "storyboard.", "projects.", "gross.", "prompt.nightshift.", "prompt.storyboard.",
                "prompt.project.")
    keys = [k for k in i18n.keys() if k.startswith(prefixes)]
    assert len(keys) > 150
    for key in keys:
        assert i18n.msg(key, "en").strip() and i18n.msg(key, "de").strip(), key
