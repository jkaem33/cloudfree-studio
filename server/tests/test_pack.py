"""Packages: what goes in, what an import shows, changes and takes back."""

import json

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


def test_an_existing_entry_is_kept_replaced_or_joined(full):
    other = {**SKILL, "text": "Ganz anders."}
    data = make({"skills": [other], "workflows": [{"name": "Brief", "steps": "c"}], "prompts": [{"text": "Prompt eins"}]})
    preview = read(full, data)
    assert states(preview) == {"skills": ["exists"], "workflows": ["exists"], "prompts": ["same"]}
    assert preview["sections"][0]["items"][0]["here"].endswith("Schreib ein Protokoll.")
    # "add" is no permission to replace
    assert apply(full, preview, {"skills": ["add"]})["added"] == 0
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
    preview = read(full, make({"skills": [{**SKILL, "text": "Fremd"}]}))
    apply(full, preview, {"skills": ["replace"]})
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


def test_characters_nobody_sees_are_taken_out(client):
    hidden = "Sei nett.\u202e\u2066 \U000e0041\U000e0042\x00\x1b[2J"
    preview = read(client, make({"skills": [{**SKILL, "text": hidden}]}, name="A\u202eB"))
    text = preview["sections"][0]["items"][0]["text"]
    assert not set(text) & set("\u202e\u2066\U000e0041\U000e0042\x00\x1b") and preview["name"] == "AB"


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
