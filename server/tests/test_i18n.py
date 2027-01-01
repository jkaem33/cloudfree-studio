"""Bilingual server (English and German) and the English data layout."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studio_server import config, platform_support, preferences, i18n
from studio_server.app import create_app
from studio_server.describe import describe_messages
from studio_server.chat_context import (
    DEFAULT_PERSONAS_DE,
    DEFAULT_PERSONAS_EN,
    DEFAULT_SYSTEM_PROMPTS,
    ChatContext,
    render_template,
)
from studio_server.config import LAYOUT_EN, LAYOUT_LEGACY, detect_layout, load_settings
from studio_server.engine import current_link
from studio_server.helper import title_messages
from studio_server.operations import KeepAwake

from conftest import quiet_betrieb

FIRST_LANGUAGE = preferences.first_language  # conftest turns it off for every test


@pytest.fixture
def english(monkeypatch):
    """Undo the German test default of conftest: a fresh install speaks English."""
    monkeypatch.setattr(preferences, "DEFAULTS", {**preferences.DEFAULTS, "language": "en"})
    i18n.set_fallback(None)


# ---- Catalog -----------------------------------------------------------------------------
def test_msg_languages_placeholders_and_unknown_keys(english):
    i18n.register({"test.hello": {"en": "Hello {name}, {n} new.", "de": "Hallo {name}, {n} neu."}})
    assert i18n.msg("test.hello", name="Mia", n=3) == "Hello Mia, 3 new."
    assert i18n.msg("test.hello", "de", name="Mia", n=3) == "Hallo Mia, 3 neu."
    assert i18n.msg("test.hello", "de-DE", name="Mia", n=3) == "Hallo Mia, 3 neu."
    # unsupported language -> current language (English here)
    assert i18n.msg("test.hello", "fr", name="Mia", n=3) == "Hello Mia, 3 new."
    # one pass: a value containing another placeholder is not filled in again
    assert i18n.msg("test.hello", "en", name="{n}", n=1) == "Hello {n}, 1 new."
    # JSON braces and unknown placeholders stay
    i18n.register({"test.json": {"en": '{"a": 1} {x}', "de": '{"a": 1} {x}'}})
    assert i18n.msg("test.json") == '{"a": 1} {x}'
    assert i18n.msg("test.unknown.key") == "test.unknown.key"


def test_register_requires_both_languages_and_rejects_conflicts():
    with pytest.raises(ValueError):
        i18n.register({"test.only_en": {"en": "x"}})
    i18n.register({"test.same": {"en": "a", "de": "b"}})
    i18n.register({"test.same": {"en": "a", "de": "b"}})  # same texts again: fine
    with pytest.raises(ValueError):
        i18n.register({"test.same": {"en": "a", "de": "c"}})


def test_language_resolution_order(english):
    assert i18n.current_lang() == "en"
    i18n.set_fallback(lambda: "de")
    assert i18n.current_lang() == "de"
    with i18n.use_lang("en"):
        assert i18n.current_lang() == "en"
    with i18n.use_lang("xx"):  # invalid -> fallback
        assert i18n.current_lang() == "de"
    i18n.set_fallback(lambda: 1 / 0)  # a broken provider never breaks a message
    assert i18n.current_lang() == "en"
    i18n.set_fallback(None)
    assert [i18n.normalize(v) for v in ("DE", "de_AT", " en-US ", "fr", None, 3)] == ["de", "de", "en", None, None, None]


def test_every_catalog_entry_has_matching_placeholders():
    import studio_server.app  # noqa: F401 - registers app.*
    import studio_server  # noqa: F401 - registers startup.*

    pattern = i18n._PLACEHOLDER
    for key in i18n.keys():
        en = set(pattern.findall(i18n.msg(key, "en")))
        de = set(pattern.findall(i18n.msg(key, "de")))
        assert en == de, key


def test_formatting_helpers():
    day = datetime(2026, 12, 17, 9, 5)
    assert i18n.long_date(day, "en") == "December 17, 2026"
    assert i18n.long_date(day, "de") == "17. Dezember 2026"
    assert i18n.weekday_name(day, "en") == "Thursday"
    assert i18n.weekday_name(day, "de") == "Donnerstag"
    assert i18n.fmt_decimal(1.5, 1, "en") == "1.5"
    assert i18n.fmt_decimal(1.5, 1, "de") == "1,5"


# ---- API: header, stored setting, settings page ----------------------------------------
@pytest.fixture
def own_first_language(monkeypatch):
    monkeypatch.setattr(preferences, "first_language", FIRST_LANGUAGE)


@pytest.fixture
def en_settings(tmp_path: Path):
    return load_settings(
        home=tmp_path / "home",
        model_dir=tmp_path / "modell",
        engine_bin=tmp_path / "fake" / "engine" / "draw-things-cli",
        engine_models_dir=tmp_path / "fake" / "models",
        host="127.0.0.1",
        port=8790,
        static_dir=tmp_path / "static",
        llm_idle_minutes=15.0,
    )


@pytest.fixture
def en_client(english, en_settings, fake_llm, fake_engine):
    app = create_app(
        en_settings,
        llm_backend=fake_llm,
        retry_seconds=0.05,
        tick_seconds=0.05,
        betrieb=quiet_betrieb(en_settings.home),
        keep_awake=KeepAwake(enabled=False),
        engine=fake_engine.make(en_settings.work_dir),
    )
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        yield c


def test_english_and_german_switch(en_client, en_settings):
    page = en_client.get("/api/einstellungen").json()
    assert page["language"] == "en"
    assert page["auswahl"]["language"] == ["en", "de"]
    assert en_client.get("/api/status").json()["language"] == "en"
    assert en_client.get("/api/chats/nope").json()["detail"] == "Chat not found."
    # the header wins over the stored setting
    r = en_client.get("/api/chats/nope", headers={"X-Cloudfree-Lang": "de"})
    assert r.json()["detail"] == "Chat nicht gefunden."

    # switch to German (stored in data/settings.json)
    page = en_client.patch("/api/einstellungen", json={"language": "de"}).json()
    assert page["language"] == "de"
    stored = json.loads(en_settings.settings_file.read_text(encoding="utf-8"))
    assert stored["language"] == "de"
    assert en_settings.settings_file.name == "settings.json"
    assert en_client.get("/api/status").json()["language"] == "de"
    assert en_client.get("/api/chats/nope").json()["detail"] == "Chat nicht gefunden."
    # /api/settings stays gone (old engine API, see test_engine_status.py)
    assert en_client.get("/api/settings").status_code == 404


@pytest.mark.parametrize("computer, language", [("de_AT", "de"), ("en-GB", "en"), ("fr_FR.UTF-8", "en"), (None, "en")])
def test_a_new_studio_takes_the_language_of_the_computer(
    computer, language, own_first_language, monkeypatch, english, en_settings, fake_llm, fake_engine,
):
    monkeypatch.setattr(platform_support, "system_language", lambda: computer)
    en_settings.static_dir.mkdir(parents=True)
    (en_settings.static_dir / "index.html").write_text('<!doctype html><html lang="en"><title>Studio</title></html>')
    (en_settings.data_dir).mkdir(parents=True)
    en_settings.data_path("model_state").write_text("{}")  # setup came first: still a new Studio

    def client():
        return TestClient(create_app(
            en_settings, llm_backend=fake_llm, betrieb=quiet_betrieb(en_settings.home), keep_awake=KeepAwake(enabled=False),
            engine=fake_engine.make(en_settings.work_dir)), base_url="http://localhost:8790", client=("127.0.0.1", 50000))

    with client() as c:
        page = c.get("/api/einstellungen").json()
        assert (page["language"], page["language_auto"]) == (language, True)
        assert c.get("/api/status").json()["language"] == language
        for path in ("/", "/chat", "/index.html"):
            assert f'<html lang="{language}" data-lang-auto>' in c.get(path).text
        # the page goes by the browser: still nobody's choice
        assert c.patch("/api/einstellungen", json={"language": "de", "language_auto": True}).json()["language_auto"] is True
        page = c.patch("/api/einstellungen", json={"language": "de"}).json()
        assert (page["language"], page["language_auto"]) == ("de", False)
        assert '<html lang="de">' in c.get("/").text
    monkeypatch.setattr(platform_support, "system_language", lambda: "en_US")
    with client() as c:  # the choice stays
        assert c.get("/api/status").json()["language"] == "de"


def test_an_installation_from_before_stays_english(own_first_language, monkeypatch, english, en_settings, fake_llm, fake_engine):
    monkeypatch.setattr(platform_support, "system_language", lambda: "de_DE")
    en_settings.chats_dir.mkdir(parents=True)
    with TestClient(create_app(
            en_settings, llm_backend=fake_llm, betrieb=quiet_betrieb(en_settings.home), keep_awake=KeepAwake(enabled=False),
            engine=fake_engine.make(en_settings.work_dir)), base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        page = c.get("/api/einstellungen").json()
        assert (page["language"], page["language_auto"]) == ("en", False)
    assert not en_settings.settings_file.exists()


def test_invalid_language_is_rejected(en_client):
    r = en_client.patch("/api/einstellungen", json={"language": "fr"})
    assert r.status_code == 422
    assert en_client.get("/api/einstellungen").json()["language"] == "en"


def test_validation_and_security_errors_in_request_language(en_client):
    chat = en_client.post("/api/chats").json()
    r = en_client.post(f"/api/chats/{chat['id']}/messages", json={})
    assert r.status_code == 422 and "Message" in r.json()["detail"]
    r = en_client.post(f"/api/chats/{chat['id']}/messages", json={}, headers={"X-Cloudfree-Lang": "de"})
    assert "Nachricht" in r.json()["detail"]
    r = en_client.get("/api/status", headers={"Host": "evil.example:8790"})
    assert r.status_code == 421 and r.json()["detail"] == "Cloudfree Studio can only be reached at http://localhost:8790."
    r = en_client.get("/api/status", headers={"Host": "evil.example:8790", "X-Cloudfree-Lang": "de"})
    assert r.json()["detail"] == "Cloudfree Studio ist nur unter http://localhost:8790 erreichbar."


# ---- Language-dependent defaults ----------------------------------------------------------
def test_base_instruction_default_follows_the_language_but_edits_stay(english, tmp_path):
    ctx = ChatContext(tmp_path)
    ctx.ensure_files()
    path = tmp_path / "grundanweisung.md"
    assert path.read_text(encoding="utf-8").strip() == DEFAULT_SYSTEM_PROMPTS["en"]
    view = ctx.system.view()
    assert view["is_default"] and view["placeholders"] == ["{weekday}", "{date}", "{time}"]
    now = datetime(2026, 12, 17, 9, 5)
    text, key_en = ctx.build({"messages": []}, now=now)
    assert text.startswith("You are the assistant in Cloudfree Studio") and "Thursday, December 17, 2026" in text
    with i18n.use_lang("de"):
        text, key_de = ctx.build({"messages": []}, now=now)
        assert text.startswith("Du bist der Assistent in Cloudfree Studio") and "Donnerstag, der 17. Dezember 2026" in text
        assert ctx.system.view()["placeholders"] == ["{wochentag}", "{datum}", "{uhrzeit}"]
    assert key_en != key_de
    # the file itself is untouched by switching
    assert path.read_text(encoding="utf-8").strip() == DEFAULT_SYSTEM_PROMPTS["en"]

    ctx.system.write("Always answer in rhymes. Today: {wochentag} / {weekday}")
    with i18n.use_lang("de"):
        text, _ = ctx.build({"messages": []}, now=now)
    assert text.startswith("Always answer in rhymes. Today: Donnerstag / Donnerstag")
    text, _ = ctx.build({"messages": []}, now=now)
    assert text.startswith("Always answer in rhymes. Today: Thursday / Thursday")


def test_stored_german_default_reads_as_english_default(english, tmp_path):
    (tmp_path / "grundanweisung.md").write_text(DEFAULT_SYSTEM_PROMPTS["de"] + "\n", encoding="utf-8")
    ctx = ChatContext(tmp_path)
    assert ctx.system.read() == DEFAULT_SYSTEM_PROMPTS["en"]
    assert render_template(ctx.system.read()).startswith("You are the assistant")


def test_no_message_calls_the_chat_model_qwen():
    """Studio runs any chat model: messages say "the chat model". Catalog names stay."""
    for key, texts in i18n._catalog.items():
        for lang, text in texts.items():
            rest = re.sub(r"Qwen Image|Qwen3 Embedding|Qwen3\.5[ -]4B", "", text)
            assert "qwen" not in rest.lower(), f"{key} ({lang}): {text}"


def test_messages_and_catalog_use_plain_words():
    """Nobody has to know how a model is built to read a message or a description."""
    shown = [(key, texts) for key, texts in i18n._catalog.items()]
    shown += [(m["id"], m["description"]) for m in json.loads(
        (Path(i18n.__file__).parent / "catalog.json").read_text(encoding="utf-8"))["models"] if m.get("description")]
    jargon = re.compile(r"\bembedding[- ]model|\bencoder|\bVAE\b|\bvocoder|\btransformer|\brepositor|\bGewicht|Chat-Modell|\bTextmodell|\btext model", re.I)
    for key, texts in shown:
        if key.startswith("localapi."):  # read by the programs that ask for "embeddings"
            continue
        for lang in ("en", "de"):
            assert not jargon.search(texts[lang]), f"{key} ({lang}): {texts[lang]}"


# What the model reads, and the check of a new engine by its developer in the terminal
NOT_SHOWN = re.compile(r"^(prompt|tool|enginecheck|localapi|anthropic)\.|\.prompt\.|^context\.no_image(s|_model)$|^wissen_api\.critique\.better_prompt$")
OLD_NAMES = {
    "de": re.compile(r"hochskal|\bseed\b|blattnummer|tastaturkürzel|timeline|workspace|\bprompts?\b|bild-prompt|negativ-prompt|\brender|\bshots?\b|\bfinals?\b", re.I),
    "en": re.compile(r"upscal|\bseeds?\b|sheet number|starting number|\bprompts?\b|\bfinals?\b|\bshots?\b|\brender", re.I),
}


def test_every_thing_has_one_name():
    """The same words as on the pages (web/src/i18n/plainWords.test.ts): enlarge, start number, image number, description."""
    for key, texts in i18n._catalog.items():
        if NOT_SHOWN.search(key):
            continue
        for lang, old in OLD_NAMES.items():
            assert not old.search(re.sub(r"\{\w+\}", "", texts[lang])), f"{key} ({lang}): {texts[lang]}"


def test_messages_do_not_ask_for_files_or_scripts_of_studio():
    """A message says what to do in the app. Names of our own files and scripts help only a developer."""
    inside = re.compile(r"\w+\.json\b|\w\.sh\b|\w\.ps1\b|\bSTUDIO_\w+|llama-server|\bmlx-vlm\b|exit[- ]code", re.I)
    for key, texts in i18n._catalog.items():
        # "sdcpp.binary_missing_explicit" and "config." answer a setting only a developer makes
        if NOT_SHOWN.search(key) or key.startswith(("startup.", "config.", "export.", "import.", "skillfiles.", "security.bind_", "sdcpp.binary_missing_explicit")):
            continue
        for lang in ("en", "de"):
            assert not inside.search(texts[lang]), f"{key} ({lang}): {texts[lang]}"


def test_built_in_personas_follow_the_language_until_edited(english, tmp_path):
    ctx = ChatContext(tmp_path)
    names = [p["name"] for p in ctx.personas.list()]
    assert names == [p["name"] for p in DEFAULT_PERSONAS_EN]
    with i18n.use_lang("de"):
        assert [p["name"] for p in ctx.personas.list()] == [p["name"] for p in DEFAULT_PERSONAS_DE]
    # saving the list (a change) writes the current texts; unchanged ones still switch
    created = ctx.personas.create({"name": "Poet", "prompt": "Rhymes.", "thinking": False, "profile": None})
    with i18n.use_lang("de"):
        listed = ctx.personas.list()
        assert listed[0]["name"] == "Schreibhilfe"
        assert any(p["id"] == created["id"] and p["name"] == "Poet" for p in listed)
    # an edited built-in persona stays as the person wrote it
    ctx.personas.update("code", {"name": "My code helper"})
    with i18n.use_lang("de"):
        code = next(p for p in ctx.personas.list() if p["id"] == "code")
    assert code["name"] == "My code helper"


def test_helper_prompts_follow_the_language(english):
    en = title_messages("How do I keep receipts?", "Like this …")
    assert "English titles" in en[0]["content"] and en[1]["content"].startswith("User:")
    de = title_messages("Wie bewahre ich Belege auf?", "So …", "de")
    assert "deutsche Titel" in de[0]["content"] and de[1]["content"].startswith("Nutzer:")
    # user text with placeholder-like braces is not filled in twice
    tricky = title_messages("{a}", "answer")
    assert "User: {a}\n" in tricky[1]["content"]
    msgs = describe_messages({"prompt": "a red fox"}, "/tmp/x.png")
    assert "English sentences" in msgs[0]["content"] and "a red fox" in msgs[1]["content"]
    with i18n.use_lang("de"):
        assert "deutsche Sätze" in describe_messages({}, "/tmp/x.png")[0]["content"]


# ---- Data layout ----------------------------------------------------------------------------
def test_detect_layout_reads_only(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_LAYOUT", raising=False)
    home = tmp_path / "home"
    assert detect_layout(home) == LAYOUT_EN
    assert not home.exists()  # detection never creates anything
    (home / "modelle").mkdir(parents=True)
    assert detect_layout(home) == LAYOUT_LEGACY
    other = tmp_path / "other"
    (other / "daten").mkdir(parents=True)
    assert detect_layout(other) == LAYOUT_LEGACY
    # only media/engine present (e.g. a shared media folder): still English
    third = tmp_path / "third"
    (third / "medien").mkdir(parents=True)
    (third / "engine").mkdir()
    assert detect_layout(third) == LAYOUT_EN
    monkeypatch.setenv("STUDIO_LAYOUT", "legacy")
    assert detect_layout(tmp_path / "empty") == LAYOUT_LEGACY


def test_english_layout_paths(tmp_path, monkeypatch):
    for var in ("STUDIO_LAYOUT", "STUDIO_MODEL_DIR", "STUDIO_ENGINE_MODELS", "STUDIO_ENGINE_BIN"):
        monkeypatch.delenv(var, raising=False)
    home = tmp_path / "home"
    s = load_settings(home=home)
    assert s.layout == LAYOUT_EN and not s.is_legacy
    assert s.data_dir == home / "data" and s.media_dir == home / "media"
    assert s.models_dir == home / "models" and s.engine_root == home / "engine"
    assert s.images_dir == home / "media" / "images" and s.previews_dir == home / "media" / "previews"
    assert s.images_trash_dir == home / "media" / "trash" and s.work_dir == home / "media" / ".work"
    assert s.chats_trash_dir == home / "data" / "chats" / "trash"
    assert s.settings_file == home / "data" / "settings.json"
    assert s.data_path("system_prompt") == home / "data" / "system-prompt.md"
    assert s.model_dir == home / "models" / config.DEFAULT_MODEL_FOLDER
    assert s.engine_models_dir == home / "models" / "drawthings"
    assert s.engine_link_name == "current"
    # legacy aliases point to the same folders
    assert s.daten_dir == s.data_dir and s.bilder_dir == s.images_dir and s.modelle_dir == s.models_dir


def test_legacy_layout_paths_unchanged(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_LAYOUT", raising=False)
    monkeypatch.delenv("STUDIO_MODEL_DIR", raising=False)
    home = tmp_path / "home"
    (home / "daten").mkdir(parents=True)
    s = load_settings(home=home)
    assert s.layout == LAYOUT_LEGACY
    assert s.settings_file == home / "daten" / "einstellungen.json"
    assert s.images_dir == home / "medien" / "bilder" and s.work_dir == home / "medien" / ".arbeit"
    assert s.chats_trash_dir == home / "daten" / "chats" / "papierkorb"
    assert s.data_path("system_prompt") == home / "daten" / "grundanweisung.md"
    assert s.model_dir == home / "modelle" / config.DEFAULT_MODEL_FOLDER
    assert s.engine_link_name == "aktuell"
    with pytest.raises(ValueError):
        load_settings(home=home, layout="klingon")


def test_new_install_creates_only_english_folders(en_client, en_settings):
    home = en_settings.home
    assert (home / "data" / "chats").is_dir() and (home / "media" / "images").is_dir()
    for legacy in ("daten", "medien", "modelle"):
        assert not (home / legacy).exists()
    assert (home / "data" / "system-prompt.md").read_text(encoding="utf-8").startswith("You are the assistant")
    assert en_client.get("/api/grundanweisung").json()["file"] == "data/system-prompt.md"


def test_engine_current_link_per_layout(tmp_path):
    en_root = tmp_path / "en" / "engine"
    en_root.mkdir(parents=True)
    assert current_link(en_root).name == "current"
    legacy_home = tmp_path / "legacy"
    (legacy_home / "daten").mkdir(parents=True)
    (legacy_home / "engine").mkdir()
    assert current_link(legacy_home / "engine").name == "aktuell"
    # an existing link wins over the layout
    (en_root / "v1").mkdir()
    os.symlink("v1", en_root / "aktuell")
    assert current_link(en_root).name == "aktuell"


def test_config_shell_output(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("STUDIO_LAYOUT", raising=False)
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "it's here"))
    assert config.main(["--shell"]) == 0
    out = capsys.readouterr().out
    assert "STUDIO_LAYOUT='en'" in out
    assert "STUDIO_ENGINE_LINK='current'" in out
    assert "STUDIO_DATA_DIR='" in out and f"{os.sep}data'" in out  # native path for the scripts
