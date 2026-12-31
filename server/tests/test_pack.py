"""Packages: what goes in, what an import shows, changes and takes back."""

import json
import time

import pytest

from studio_server import enterprise, pack

SKILL = {"name": "Protokoll", "when": "Notizen aus einem Treffen", "text": "Schreib ein Protokoll."}
NODE = {"id": 1, "parents": [], "kind": "infer", "instruction": "Fass zusammen", "condition": "", "invert": False, "repeat": 1, "retries": 0}


@pytest.fixture(autouse=True)
def english(client):
    client.headers["X-Cloudfree-Lang"] = "en"


def page(client, **values):
    state = client.get("/api/workspace/state").json()
    r = client.put("/api/workspace/state", json={"id": state["id"], "values": {k: json.dumps(v) for k, v in values.items()}})
    assert r.status_code == 200, r.text


def stored(client, key):
    raw = client.get("/api/workspace/state").json()["values"].get(key)
    return None if raw is None else json.loads(raw)


def make(content, **head):
    return json.dumps({"format": pack.FORMAT, "version": 1, "name": "Büro", "content": content, **head}).encode()


def read(client, data, status=200):
    r = client.post("/api/pack/read", content=data, headers={"Content-Type": "application/json"})
    assert r.status_code == status, r.text
    return r.json()


def states(preview):
    return {s["id"]: [i["state"] for i in s["items"]] for s in preview["sections"]}


def apply(client, preview, choices=None, status=200, **more):
    if choices is None:
        choices = {s["id"]: ["add" if i["state"] == "new" else "keep" for i in s["items"]] for s in preview["sections"]}
    r = client.post("/api/pack/apply", json={"token": preview["token"], "choices": choices, **more})
    assert r.status_code == status, r.text
    return r.json()


@pytest.fixture
def full(client):
    client.post("/api/personas", json={"name": "Lektorin", "prompt": "Achte auf Kommas.", "thinking": True, "profile": "praezise"})
    client.post("/api/skills", json=SKILL)
    client.post("/api/manners", json={"name": "Knapp", "text": "Ein Satz."})
    client.put("/api/grundanweisung", json={"text": "Antworte auf Deutsch."})
    client.patch("/api/einstellungen", json={"chat_check": True, "papierkorb_tage": 30})
    page(client, **{"studio.prompts": ["Prompt eins", "Prompt zwei"], "studio.workflows": [{"name": "Brief", "steps": "a\nb"}],
                    "studio.localTools.v1": [{"name": "Kurz", "nodes": [NODE]}, {"name": "kaputt", "nodes": "x"}],
                    "studio.layouts": [{"name": "Breit", "tab": "textTab", "split": 40, "expert": True}],
                    "studio.shortcuts.v1": {"keys": {"chat.find": "mod+j"}, "plain": False},
                    "studio.facts.v1": {"Ort": "geheim-Fakt"}, "studio.agentNotes": "geheim-Notiz"})
    client.post("/api/notizen", json={"text": "geheim-Notiz-Chat"})
    return client


def everything(client):
    return {s["id"]: [i["key"] for i in s["items"]] for s in client.get("/api/pack").json()["sections"]}


def test_the_list_holds_the_own_content_and_nothing_private(full):
    body = full.get("/api/pack").json()
    names = {s["id"]: [i["name"] for i in s["items"]] for s in body["sections"]}
    assert names == {"personas": ["Lektorin"], "skills": ["Protokoll"], "manners": ["Knapp"], "instruction": ["Base instruction"],
                     "prompts": ["Prompt eins", "Prompt zwei"], "workflows": ["Brief"], "tools": ["Kurz"], "layouts": ["Breit"],
                     "settings": ["Look for something overlooked after longer answers"], "shortcuts": ["Own shortcuts"]}
    assert "geheim" not in json.dumps(body) and body["undo"] is None


def test_only_chosen_entries_are_in_the_file(full):
    keys = everything(full)
    r = full.post("/api/pack/export", json={"name": "Büro / Süd", "note": "Für dich", "chosen": {"skills": keys["skills"], "prompts": keys["prompts"][:1]}})
    assert r.status_code == 200 and "B%C3%BCro%20-%20S%C3%BCd.cfspack" in r.headers["content-disposition"]
    data = r.json()
    assert data["content"] == {"skills": [SKILL], "prompts": [{"text": "Prompt eins"}]} and data["note"] == "Für dich" and data["studio"]
    assert "geheim" not in r.text
    assert full.post("/api/pack/export", json={"chosen": {"skills": ["0" * 16]}}).status_code == 409
    assert full.post("/api/pack/export", json={"chosen": {}}).status_code == 422


def test_a_whole_package_moves_to_an_empty_studio_and_back(full, make_app, tmp_path, monkeypatch):
    data = full.post("/api/pack/export", json={"name": "Alles", "chosen": everything(full)}).content
    # empty this one: everything of it is gone, then it comes back
    for kind in ("personas", "skills", "manners"):
        for item in full.get(f"/api/{kind}").json()[kind]:
            if item["name"] in ("Lektorin", "Protokoll", "Knapp"):
                assert full.delete(f"/api/{kind}/{item['id']}").status_code == 204
    full.put("/api/grundanweisung", json={"text": ""})
    full.patch("/api/einstellungen", json={"chat_check": False})
    page(full, **{"studio.prompts": [], "studio.workflows": [], "studio.localTools.v1": [], "studio.layouts": [], "studio.shortcuts.v1": {}})
    preview = read(full, data)
    assert states(preview) == {"personas": ["new"], "skills": ["new"], "manners": ["new"], "instruction": ["new"], "prompts": ["new", "new"],
                               "workflows": ["new"], "tools": ["new"], "layouts": ["new"], "settings": ["exists"], "shortcuts": ["new"]}
    assert everything(full)["skills"] == []  # looking changes nothing
    choices = {s["id"]: ["add" if i["state"] == "new" else "replace" for i in s["items"]] for s in preview["sections"]}
    result = apply(full, preview, choices)
    assert result["failed"] == [] and result["added"] + result["replaced"] == 11 and result["undo"]["name"] == "Alles"
    skill = full.get("/api/skills").json()["skills"][0]
    assert {k: skill[k] for k in SKILL} == SKILL and skill["enabled"] is False  # foreign instructions wait for the person
    persona = next(p for p in full.get("/api/personas").json()["personas"] if p["name"] == "Lektorin")
    assert persona["thinking"] is True and persona["profile"] == "praezise"
    assert stored(full, "studio.prompts") == ["Prompt zwei", "Prompt eins"]
    assert stored(full, "studio.localTools.v1") == [{"name": "Kurz", "nodes": [NODE]}]
    assert stored(full, "studio.shortcuts.v1") == {"keys": {"chat.find": "mod+j"}, "plain": False}
    assert full.get("/api/einstellungen").json()["chat_check"] is True
    # the token is used up
    apply(full, preview, choices, 409)
    undone = full.post("/api/pack/undo").json()
    assert undone == {"undone": 11, "kept": []}
    assert everything(full) == {k: [] for k in everything(full)}
    assert stored(full, "studio.facts.v1") == {"Ort": "geheim-Fakt"}
    assert full.post("/api/pack/undo").status_code == 409


def test_a_prompt_with_a_space_at_its_end_is_known_again(full):
    page(full, **{"studio.prompts": ["Kürze das: "]})
    keys = [i["key"] for s in full.get("/api/pack").json()["sections"] if s["id"] == "prompts" for i in s["items"]]
    data = full.post("/api/pack/export", json={"chosen": {"prompts": keys}}).content
    assert states(read(full, data)) == {"prompts": ["same"]}


def test_a_saved_text_takes_its_name_along(full):
    page(full, **{"studio.promptNames": [{"name": "Erster", "text": "Prompt eins"}, {"name": "weg", "text": "nicht mehr da"}, "kaputt"]})
    items = next(s["items"] for s in full.get("/api/pack").json()["sections"] if s["id"] == "prompts")
    assert [i["name"] for i in items] == ["Erster", "Prompt zwei"]
    data = full.post("/api/pack/export", json={"chosen": {"prompts": [i["key"] for i in items]}}).content
    assert json.loads(data)["content"]["prompts"] == [{"text": "Prompt eins", "name": "Erster"}, {"text": "Prompt zwei"}]
    assert states(read(full, data)) == {"prompts": ["same", "same"]}
    page(full, **{"studio.prompts": ["mein"], "studio.promptNames": [{"name": "Meiner", "text": "mein"}]})
    preview = read(full, data)
    assert [i["name"] for i in preview["sections"][0]["items"]] == ["Erster", "Prompt zwei"]
    apply(full, preview)
    assert stored(full, "studio.prompts") == ["Prompt zwei", "Prompt eins", "mein"]
    assert stored(full, "studio.promptNames") == [{"name": "Erster", "text": "Prompt eins"}, {"name": "Meiner", "text": "mein"}]
    # a name that cannot be passed on does not keep the text back
    page(full, **{"studio.promptNames": [{"name": "x" * 900, "text": "mein"}]})
    assert "mein" in [i["name"] for s in full.get("/api/pack").json()["sections"] if s["id"] == "prompts" for i in s["items"]]


def test_an_existing_entry_is_kept_replaced_or_joined(full):
    other = {**SKILL, "text": "Ganz anders."}
    data = make({"skills": [other], "workflows": [{"name": "Brief", "steps": "c"}], "prompts": [{"text": "Prompt eins"}]})
    preview = read(full, data)
    assert states(preview) == {"skills": ["exists"], "workflows": ["exists"], "prompts": ["same"]}
    assert preview["sections"][0]["items"][0]["here"].endswith("Schreib ein Protokoll.")
    # "add" is no permission to replace, and that is said
    result = apply(full, preview, {"skills": ["add"]})
    assert result["added"] == 0 and [f["name"] for f in result["failed"]] == ["Protokoll"]
    assert apply(full, preview)["replaced"] == 0 and full.get("/api/pack").json()["undo"] is None
    result = apply(full, preview, {"skills": ["both"], "workflows": ["replace"], "prompts": ["add"]}, skills_on=True)
    assert (result["added"], result["replaced"]) == (1, 1)
    found = {s["name"]: s for s in full.get("/api/skills").json()["skills"]}
    assert found["Protokoll"]["text"] == SKILL["text"] and found["Protokoll (2)"]["text"] == "Ganz anders." and found["Protokoll (2)"]["enabled"]
    assert stored(full, "studio.workflows") == [{"name": "Brief", "steps": "c"}]
    full.post("/api/pack/undo")
    assert [s["name"] for s in full.get("/api/skills").json()["skills"]] == ["Protokoll"]
    assert stored(full, "studio.workflows") == [{"name": "Brief", "steps": "a\nb"}]


def test_a_replaced_skill_is_switched_off_and_undo_brings_back_text_and_switch(full):
    preview = read(full, make({"skills": [{**SKILL, "text": "Fremd"}, {**SKILL, "name": "Neu"}], "workflows": [{"name": "Brief", "steps": "c"}]}))
    assert [i["on"] for s in preview["sections"] for i in s["items"]] == [True, False, False]  # the page says before that it goes off
    done = apply(full, preview, {"skills": ["replace", "add"], "workflows": ["replace"]})["done"]
    assert done == [{"section": "Skills", "name": "Protokoll", "do": "replaced", "off": True}, {"section": "Skills", "name": "Neu", "do": "added", "off": True},
                    {"section": "Workflows", "name": "Brief", "do": "replaced", "off": False}]
    assert full.get("/api/skills").json()["skills"][0]["enabled"] is False
    full.post("/api/pack/undo")
    skill = full.get("/api/skills").json()["skills"][0]
    assert skill["enabled"] is True and skill["text"] == SKILL["text"]


def test_undo_keeps_what_the_person_has_changed_since(full):
    preview = read(full, make({"skills": [{**SKILL, "name": "Neu"}, {**SKILL, "name": "Neu 2"}], "prompts": [{"text": "von dir"}, {"text": "auch"}]}))
    apply(full, preview)
    ids = {s["name"]: s["id"] for s in full.get("/api/skills").json()["skills"]}
    full.patch(f"/api/skills/{ids['Neu']}", json={"text": "von mir verbessert"})
    page(full, **{"studio.prompts": ["mein Zusatz", *stored(full, "studio.prompts")]})
    assert full.post("/api/pack/undo").json() == {"undone": 3, "kept": ["Neu"]}
    assert {s["name"] for s in full.get("/api/skills").json()["skills"]} == {"Protokoll", "Neu"}
    assert stored(full, "studio.prompts") == ["mein Zusatz", "Prompt eins", "Prompt zwei"]


def test_what_a_package_brings_is_marked_and_undo_takes_the_mark_back(full):
    own = full.get("/api/skills").json()["skills"][0]
    assert "imported" not in own
    data = make({"skills": [{**SKILL, "text": "Fremd"}], "personas": [{"name": "Neu", "prompt": "x"}], "manners": [{"name": "Neu", "text": "x"}]})
    apply(full, read(full, data), {"skills": ["replace"], "personas": ["add"], "manners": ["add"]})

    def marks():
        return {k: {i["name"]: i.get("imported") for i in full.get(f"/api/{k}").json()[k]} for k in ("skills", "personas", "manners")}

    after = marks()
    assert after["skills"] == {"Protokoll": True} and after["personas"]["Neu"] and after["personas"]["Lektorin"] is None and after["manners"]["Neu"]
    apply(full, read(full, make({"skills": [{**SKILL, "text": "Noch einmal"}]})), {"skills": ["replace"]})
    full.post("/api/pack/undo")
    assert marks()["skills"] == {"Protokoll": True}  # what was there before came from a package too


def test_an_import_from_before_the_marks_gets_them_at_the_next_start(full, make_app, settings):
    """Its undo note is the only trace of what came from the file."""
    context = full.app.state.studio.context
    apply(full, read(full, make({"skills": [{**SKILL, "name": "Neu"}], "instruction": [{"text": "Fremd"}]})), {"skills": ["add"], "instruction": ["replace"]})
    path = settings.data_path("pack_undo")
    note = json.loads(path.read_text("utf-8"))
    path.write_text(json.dumps({**note, "version": 1}), "utf-8")
    context.skills._save([{k: v for k, v in s.items() if k != "imported"} for s in context.skills.list()])
    context.system.origin_path.unlink()
    assert not context.system.imported()
    pack.Packs(full.app.state.studio).mark_earlier()
    assert {s["name"]: s.get("imported") for s in context.skills.list()} == {"Neu": True, "Protokoll": None}
    assert context.system.imported()


def test_undo_without_a_word_about_the_text_before_keeps_the_mark(full, settings):
    system = full.app.state.studio.context.system
    for text in ("Fremd", "Auch fremd"):
        apply(full, read(full, make({"instruction": [{"text": text}]})), {"instruction": ["replace"]})
    path = settings.data_path("pack_undo")
    path.write_text(path.read_text("utf-8").replace('"imported": true', '"other": 1'), "utf-8")
    assert '"other"' in path.read_text("utf-8")
    full.post("/api/pack/undo")
    assert system.read() == "Fremd" and system.imported()


# ---- The undo note comes first ---------------------------------------------------------------------
class Crash(BaseException):
    """The computer goes off in the middle."""


@pytest.mark.parametrize("before", [True, False])
def test_a_crash_leaves_a_way_back(full, monkeypatch, before):
    """Before or after the section is saved: the undo note is there, and the undo works."""
    studio = full.app.state.studio
    preview = read(full, make({"skills": [{**SKILL, "text": "Fremd"}], "prompts": [{"text": "neu"}]}))
    real = pack.Skills.finish

    def finish(self):
        if not before:
            real(self)
        raise Crash

    monkeypatch.setattr(pack.Skills, "finish", finish)
    with pytest.raises(Crash):
        packs = pack.Packs(studio)
        packs._read = (preview["token"], {"name": "Büro"}, pack.read_pack(make({"skills": [{**SKILL, "text": "Fremd"}], "prompts": [{"text": "neu"}]}))[1])
        packs.apply(pack.ApplyIn(token=preview["token"], choices={"skills": ["replace"], "prompts": ["add"]}))
    monkeypatch.setattr(pack.Skills, "finish", real)
    assert full.get("/api/skills").json()["skills"][0]["text"] == (SKILL["text"] if before else "Fremd")
    assert full.get("/api/pack").json()["undo"]["name"] == "Büro"
    assert full.post("/api/pack/undo").json() == {"undone": 1, "kept": []}
    skill = full.get("/api/skills").json()["skills"][0]
    assert skill["text"] == SKILL["text"] and skill["enabled"] is True and "imported" not in skill


def test_without_an_undo_note_nothing_is_changed(full, monkeypatch):
    """A full disk: the texts of the person are not replaced if their old state cannot be noted."""
    data = make({"skills": [{**SKILL, "text": "Fremd"}], "instruction": [{"text": "Fremd"}]})
    preview = read(full, data)
    real = pack.write_json

    def full_disk(path, *args, **kwargs):
        if "undo" in path.name:
            raise OSError(28, "No space left on device")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(pack, "write_json", full_disk)
    result = apply(full, preview, {"skills": ["replace"], "instruction": ["replace"]})
    assert result["replaced"] == 0 and len(result["failed"]) == 2 and result["undo"] is None
    assert full.get("/api/skills").json()["skills"][0]["text"] == SKILL["text"]
    assert full.get("/api/grundanweisung").json()["text"] == "Antworte auf Deutsch."


def test_a_failed_import_keeps_the_note_of_the_one_before(full, monkeypatch):
    apply(full, read(full, make({"skills": [{**SKILL, "text": "Erstes"}]}, name="Erstes")), {"skills": ["replace"]})
    preview = read(full, make({"skills": [{**SKILL, "text": "Zweites"}]}, name="Zweites"))
    # the person writes into the same list while the import runs
    real = pack.Packs._save_note

    def meanwhile(self, *args):
        real(self, *args)
        self.studio.context.skills.create({"name": "Von mir", "when": "x", "text": "x"})

    monkeypatch.setattr(pack.Packs, "_save_note", meanwhile)
    result = apply(full, preview, {"skills": ["replace"]})
    monkeypatch.setattr(pack.Packs, "_save_note", real)
    assert result["replaced"] == 0 and len(result["failed"]) == 1 and result["undo"]["name"] == "Erstes"
    assert {s["name"]: s["text"] for s in full.get("/api/skills").json()["skills"]} == {"Protokoll": "Erstes", "Von mir": "x"}
    full.post("/api/pack/undo")
    assert {s["name"]: s["text"] for s in full.get("/api/skills").json()["skills"]} == {"Protokoll": SKILL["text"], "Von mir": "x"}


def test_long_saved_texts_do_not_hold_up_studio(client):
    """Two hundred here and two hundred in the file, each of them cleaned once."""
    long = "wort " * 960
    page(client, **{"studio.prompts": [f"{n} {long}" for n in range(200)]})
    data = make({"prompts": [{"text": f"neu {n} {long}"} for n in range(200)]})
    start = time.perf_counter()
    preview = read(client, data)
    assert states(preview) == {"prompts": ["new"] * 200}
    assert time.perf_counter() - start < 10


def test_damaged_entries_are_named_and_the_rest_can_be_used(client):
    deep = {"id": 1}
    data = make({
        "skills": [SKILL, {"name": "ohne Text", "when": "x", "text": " "}, {"name": "lang", "when": "x", "text": "y" * 9000}, "Text", {**SKILL, "name": "protokoll"}],
        "tools": [{"name": "Kreis", "nodes": [{**NODE, "parents": [2]}, {**NODE, "id": 2}]}, {"name": "Fremd", "nodes": [{**NODE, "kind": "shell"}]}],
        "settings": [{"key": "papierkorb_tage", "value": 7}, {"key": "chat_check", "value": "ja"}, {"key": "nacht_ab", "value": 5}],
        "shortcuts": [{"keys": {"chat.find": "mod + <b>"}}], "schedules": [deep], "notes": ["x"], "layouts": "nein",
        "prompts": [{"text": f"p{n}"} for n in range(300)],
    })
    preview = read(client, data)
    assert states(preview)["skills"] == ["new"] and len(states(preview)["prompts"]) == 200
    left = [(x["section"], x["name"]) for x in preview["left"]]
    assert ("skills", "ohne Text") in left and ("skills", "lang") in left and ("tools", "Kreis") in left and ("tools", "Fremd") in left
    assert ("", "schedules") in left and ("", "notes") in left and ("shortcuts", "Keyboard shortcuts") in left and ("layouts", "Layouts of the workspace") in left
    # allowed keys with a value Studio does not offer fail when they are written, and only they
    result = apply(client, preview, {"settings": ["replace"] * 2, "skills": ["add"]})
    assert result["added"] == 1 and len(result["failed"]) == 2
    assert client.get("/api/einstellungen").json()["papierkorb_tage"] is None


def test_what_finds_no_room_is_named_before_and_after(client):
    for n in range(28):
        client.post("/api/skills", json={**SKILL, "name": f"Meiner {n}"})
    data = make({"skills": [{**SKILL, "name": f"Skill {n}"} for n in range(41)], "layouts": [{"name": "a", "tab": "overview", "split": 50, "expert": False}] * 2,
                 "workflows": [{"name": "x", "steps": "1"}, {"name": "X", "steps": "2"}]})
    preview = read(client, data)
    skill = next(s for s in preview["sections"] if s["id"] == "skills")
    assert (skill["room"], skill["max"], len(skill["items"])) == (2, 30, 30)
    many, twice = preview["left"]
    assert many["names"] == [f"Skill {n}" for n in range(30, 41)] and many["more"] == 0 and "30" in many["reason"]
    assert twice["name"] == "X"  # the same layout twice is nothing to talk about
    result = apply(client, preview, {"skills": ["add"] * 30})
    assert [d["name"] for d in result["done"]] == ["Skill 0", "Skill 1"] and [f["name"] for f in result["failed"]] == [f"Skill {n}" for n in range(2, 30)]


def test_characters_nobody_sees_are_taken_out(client):
    hidden = "Sei nett.\u202e\u2066 \U000e0041\U000e0042\x00\x1b[2J\ufe01\U000e0101\u3164\u115f"
    preview = read(client, make({"skills": [{**SKILL, "text": hidden}]}, name="A\u202eB"))
    text = preview["sections"][0]["items"][0]["text"]
    assert not set(text) & set("\u202e\u2066\U000e0041\U000e0042\x00\x1b\ufe01\U000e0101\u3164\u115f") and preview["name"] == "AB"


@pytest.mark.parametrize("data", [b"", b"PK\x03\x04", b"[]", b"{}", b'{"format": "x", "version": 1, "content": {}}', b'{"format": NaN}', b"[" * 200_000,
                                  make({}), make({"skills": []}), make({"unknown": [1]}), make({}, version="1"), make({}, version=True)])
def test_other_files_are_refused(client, data):
    assert read(client, data, 422)["detail"]


def test_newer_and_too_large_packages_say_why(client):
    assert "newer" in read(client, make({"skills": [SKILL]}, version=2), 422)["detail"]
    big = client.post("/api/pack/read", content=b" " * (pack.FILE_BYTES + 2000))
    assert big.status_code == 413


def test_a_full_list_takes_no_more(client):
    page(client, **{"studio.layouts": [{"name": f"L{n}", "tab": "overview", "split": 50, "expert": False} for n in range(20)]})
    preview = read(client, make({"layouts": [{"name": "Neu", "tab": "overview", "split": 50, "expert": False}]}))
    result = apply(client, preview)
    assert result["added"] == 0 and result["failed"][0]["name"] == "Neu" and len(stored(client, "studio.layouts")) == 20


def test_the_strict_enterprise_profile_passes_nothing_on(monkeypatch):
    monkeypatch.setattr(enterprise, "managed", lambda: True)
    monkeypatch.setattr(enterprise, "policy", lambda: {"profile": "high"})
    assert enterprise.blocked("GET", "/api/pack") and enterprise.blocked("POST", "/api/pack/read")
