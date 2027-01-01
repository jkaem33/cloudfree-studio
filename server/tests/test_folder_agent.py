"""The agent that works in a folder: plan, rights, proposals, the check at the end, the log. No real model."""

import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studio_server import agent_files, agent_protocol, folder_agent, i18n
from studio_server.agent_protocol import Watch, parse, parse_verdict, plan_text, system_prompt, tasks_of
from studio_server.folder_agent import counts
from studio_server.text_edits import EditError

from conftest import FakeLLM, TEST_LANG, read_sse, wait_for
from test_chat_search_documents import make_pdf
from test_office import BOOK, docx, p as par

RUNS = "/api/agent/runs"
OK = '{"reached": true, "reason": "Alles da."}'


def edit(path, old, new):
    return f'{{"do":"edit","path":"{path}"}}\n<<<<<<< SEARCH\n{old}\n=======\n{new}\n>>>>>>> REPLACE'


def create(path, text):
    return f'{{"do":"create","path":"{path}"}}\n<<<<<<< CONTENT\n{text}\n>>>>>>> END'


def finish(report="Fertig."):
    return json.dumps({"do": "finish", "report": report}, ensure_ascii=False)


class Actor(FakeLLM):
    """Answers one after the other, and what it was asked. An answer can be a function: it is called when its turn comes."""

    def __init__(self):
        super().__init__()
        self.answers: list[str] = []
        self.gate: threading.Event | None = None

    def stream(self, prompt, max_tokens, **opts):
        if self.gate is not None:
            self.gate.wait(5)
        answer = self.answers.pop(0) if self.answers else finish()
        answer = answer() if callable(answer) else answer
        self.finish_reason = "stop"
        if isinstance(answer, tuple):  # cut off at the length limit
            answer, self.finish_reason = answer
        self.script = [answer[i:i + 7] for i in range(0, len(answer), 7)] or [""]
        yield from super().stream(prompt, max_tokens, **opts)

    @property
    def last(self):
        return self.messages[-1][-1]["content"]


@pytest.fixture
def fake_llm():
    return Actor()


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_WISSEN_ROOT", str(tmp_path / "home"))
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(tmp_path / "Trash"))
    (tmp_path / "Trash").mkdir()
    folder = tmp_path / "home" / "Work"
    (folder / "sub").mkdir(parents=True)
    (folder / "a.txt").write_text("eins\nzwei\ndrei\n", encoding="utf-8")
    (folder / ".env").write_text("TOKEN=1")
    (folder / "key.pem").write_text("x")
    return folder


@pytest.fixture
def client(work, make_app):
    with TestClient(make_app(), base_url="http://localhost:8790", client=("127.0.0.1", 50000),
                    headers={"X-Cloudfree-Lang": TEST_LANG}) as c:
        yield c


@pytest.fixture(autouse=True)
def _model_there(monkeypatch):
    from studio_server.models import ModelManager

    monkeypatch.setattr(ModelManager, "needs_setup", lambda _self: False)


def start(client, work, llm, answers, **body):
    llm.answers = list(answers)
    answer = client.post(RUNS, json={"folder": str(work), "goal": "Räum auf", "plan_first": False, **body})
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


def ended(client, run_id):
    return wait_for(lambda: (run := client.get(f"{RUNS}/{run_id}").json()) and not run["active"] and run)


def tools(run):
    return [s["tool"] for s in run["steps"]]


# ---- The whole way ----------------------------------------------------------------------------------
def test_plan_then_work_then_check(client, work, fake_llm):
    run_id = start(client, work, fake_llm, [
        '{"do":"list","path":""}',
        '{"do":"plan","tasks":["Zwei ändern","Notiz anlegen"],"note":"Nur wenig"}',
        '{"do":"read","path":"a.txt","task":1}', edit("a.txt", "zwei", "ZWEI"),
        create("sub/notiz.txt", "Hallo").replace('"}', '","task":2}', 1), finish("Zwei Dateien."), OK], plan_first=True)
    run = ended(client, run_id)
    assert run["status"] == "plan" and run["plan"] == "1. Zwei ändern\n2. Notiz anlegen\n\nNur wenig"
    assert run["changes"] == [] and "First make a plan" in fake_llm.messages[0][1]["content"]
    assert f"a.txt ({(work / 'a.txt').stat().st_size} B)" in fake_llm.messages[0][1]["content"]  # Windows: CRLF, 18 B

    run = client.post(f"{RUNS}/{run_id}/plan", json={"action": "start", "text": "1. Zwei ändern\n2. Notiz im Unterordner"}).json()
    assert run["status"] == "working" and [t["title"] for t in run["tasks"]] == ["Zwei ändern", "Notiz im Unterordner"]
    run = ended(client, run_id)
    assert run["status"] == "done" and run["report"] == "Zwei Dateien." and run["check"] == {"reached": True, "reason": "Alles da.", "round": 1}
    assert [t["state"] for t in run["tasks"]] == ["done", "done"]
    assert tools(run) == ["list", "plan", "read", "edit", "create", "finish", "check"]
    assert [s["phase"] for s in run["steps"]] == ["plan"] * 2 + ["work"] * 4 + ["check"]
    assert run["tokens"] > 0 and all(s["seconds"] >= 0 and s["at"] for s in run["steps"])
    # nothing was written yet
    assert (work / "a.txt").read_text() == "eins\nzwei\ndrei\n" and not (work / "sub" / "notiz.txt").exists()
    assert [(c["kind"], c["target"], c["state"], c["added"], c["removed"]) for c in run["changes"]] == [
        ("edit", "a.txt", "proposed", 1, 1), ("create", "sub/notiz.txt", "proposed", 1, 0)]
    # the plan of the person, and the check in a fresh context with the real difference
    assert "Notiz im Unterordner" in "".join(m["content"] for m in fake_llm.messages[-2])
    check = fake_llm.messages[-1]
    assert len(check) == 2 and "-zwei\n+ZWEI" in check[1]["content"] and "Hallo" in check[1]["content"]

    texts = client.get(f"{RUNS}/{run_id}/changes/1").json()
    assert (texts["before"], texts["after"]) == ("eins\nzwei\ndrei\n", "eins\nZWEI\ndrei\n")
    picks = [{"id": c["id"], "rev": c["rev"]} for c in run["changes"]]
    run = client.post(f"{RUNS}/{run_id}/decide", json={"accept": True, "changes": picks}).json()
    assert [c["state"] for c in run["changes"]] == ["accepted"] * 2
    assert (work / "a.txt").read_text() == "eins\nZWEI\ndrei\n" and (work / "sub" / "notiz.txt").read_text() == "Hallo\n"
    # one decision, one restore point
    states = client.get("/api/agent/states").json()["states"]
    assert len(states) == 1 and [f["path"] for f in states[0]["files"]] == ["a.txt", "sub/notiz.txt"]
    assert states[0]["reason"] == {"kind": "accept", "run": run_id, "goal": "Räum auf"}
    seen = client.get(f"/api/agent/states/{states[0]['id']}").json()
    back = client.post(f"/api/agent/states/{states[0]['id']}/restore", json={"mark": seen["mark"]}).json()
    assert back["problems"] == {} and (work / "a.txt").read_text() == "eins\nzwei\ndrei\n" and not (work / "sub" / "notiz.txt").exists()


def test_a_model_that_starts_before_there_is_a_plan(client, work, fake_llm):
    """It hears at once that only a plan is possible, and what one looks like: not first that its contents are missing."""
    early = '{"do":"create","path":"summary.md"}'
    run = ended(client, start(client, work, fake_llm, [early] * 5 + ['{"do":"plan","tasks":["Zusammenfassen"]}'], plan_first=True))
    assert run["status"] == "plan" and run["plan"] == "1. Zusammenfassen" and run["changes"] == []
    said = fake_llm.messages[1][-1]["content"]
    assert '"create" is not possible now' in said and '{"do":"plan","tasks":' in said and "CONTENT" not in said
    assert "geht jetzt nicht" in run["steps"][0]["note"]


def test_a_model_that_never_plans(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [create("n.txt", "x")] * 20, plan_first=True))
    assert run["status"] == "failed" and "keinen Plan" in run["reason"] and len(run["steps"]) == folder_agent.NOT_NOW_MAX
    assert not (work / "n.txt").exists()


def test_the_same_look_again_before_a_plan(client, work, fake_llm):
    """Not only right after it: two looks in turn are the same trouble."""
    read, look = '{"do":"read","path":"a.txt"}', '{"do":"list","path":""}'
    run = ended(client, start(client, work, fake_llm, [read, look, read, look, '{"do":"plan","tasks":["Eins"]}'], plan_first=True))
    assert run["status"] == "plan" and [s["ok"] for s in run["steps"]] == [True, True, False, False, True]
    said = fake_llm.messages[3][-1]["content"]
    assert "You have the result" in said and '"plan"' in said and "zwei" not in said and "finish" not in said
    assert "ausgelassen" in run["steps"][2]["note"]


def test_only_the_same_look_and_never_a_plan(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, ['{"do":"read","path":"a.txt"}'] * 20, plan_first=True))
    assert run["status"] == "failed" and "keinen Plan" in run["reason"] and len(run["steps"]) == 1 + folder_agent.NOT_NOW_MAX


def test_a_shortened_look_may_be_repeated(client, work, fake_llm, monkeypatch):
    """The conversation itself says "look again if you need it"."""
    monkeypatch.setattr(folder_agent.FolderAgent, "_room", lambda _self: (0, 3000))
    for name in "bcde":
        (work / f"{name}.txt").write_text(f"{name} word " * 900)
    reads = [json.dumps({"do": "read", "path": f"{name}.txt"}) for name in "bcdeb"]
    run = ended(client, start(client, work, fake_llm, [*reads, '{"do":"plan","tasks":["Eins"]}'], plan_first=True))
    assert run["status"] == "plan" and [s["ok"] for s in run["steps"]] == [True] * 6


def test_the_hint_to_plan_is_never_skipped(client, work, fake_llm, monkeypatch):
    """The last steps go to answers that are no action, in one turn."""
    monkeypatch.setattr(folder_agent, "PLAN_STEPS_MAX", 4)
    plan = '{"do":"plan","tasks":["Eins"]}'
    answers = ['{"do":"list"}', "Gerne!", "Gleich!", '{"do":"read","path":"a.txt"}', plan]
    run = ended(client, start(client, work, fake_llm, answers, plan_first=True))
    assert run["status"] == "plan" and tools(run) == ["list", "unclear", "unclear", "read", "plan"]
    assert "Answer with \\\"plan\\\" now." in json.dumps(fake_llm.messages[4])


def test_a_plan_with_its_tasks_behind_the_json(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [
        '{"do":"plan","note":"wichtig"}\n1. Eins\n2. Zwei', '{"do":"plan","tasks":["Eins","Zwei"],"note":"wichtig"}'], plan_first=True))
    assert run["status"] == "plan" and run["plan"] == "1. Eins\n2. Zwei\n\nwichtig" and tools(run) == ["unclear", "plan"]
    said = fake_llm.messages[1][-1]["content"]
    assert "inside the JSON" in said and '{"do":"plan","tasks":["first task","second task"]' in said


def test_goes_on_until_the_goal_is_reached(client, work, fake_llm):
    run_id = start(client, work, fake_llm, [
        finish("Schon gut."), '{"reached": false, "reason": "Die Notiz fehlt."}',
        create("n.txt", "x"), finish("Jetzt aber."), OK])
    run = ended(client, run_id)
    assert run["status"] == "done" and run["round"] == 2 and run["check"]["reached"] and run["report"] == "Jetzt aber."
    assert tools(run) == ["finish", "check", "create", "finish", "check"]
    assert any("Die Notiz fehlt." in m["content"] for m in fake_llm.messages[2])


def test_says_honestly_that_it_is_not_reached(client, work, fake_llm):
    no = '{"reached": false, "reason": "Es fehlt etwas."}'
    run = ended(client, start(client, work, fake_llm, [finish(), no, finish(), no, finish(), no], rounds=2))
    assert run["round"] == 2 and run["check"] == {"reached": False, "reason": "Es fehlt etwas.", "round": 2}
    assert run["status"] == "done" and "2 Durchgänge" in run["reason"] and len(fake_llm.answers) == 2


def test_an_unclear_check_is_never_a_yes(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [finish(), "Sieht gut aus!", '{"reached": "yes"}']))
    assert run["check"]["reached"] is None and "nicht prüfen" in run["check"]["reason"]


# ---- Rights -----------------------------------------------------------------------------------------
def test_read_only_changes_nothing(client, work, fake_llm):
    before = {p: p.read_bytes() for p in work.rglob("*") if p.is_file()}
    run = ended(client, start(client, work, fake_llm, [
        create("n.txt", "x"), '{"do":"delete","path":"a.txt"}', '{"do":"read","path":"a.txt"}', finish("Es sind drei Zeilen."), OK],
        rights="read"))
    assert run["status"] == "done" and run["changes"] == [] and tools(run) == ["unclear", "unclear", "read", "finish", "check"]
    assert {p: p.read_bytes() for p in work.rglob("*") if p.is_file()} == before
    assert '"create"' not in system_prompt("read") and '"create"' in system_prompt("ask")


def test_the_last_lock_of_read_only(client, work):
    agent = client.app.state.studio.folder_agent
    job = folder_agent.Job(Path("x"), {"rights": "read", "folder": str(work), "changes": []})
    with pytest.raises(PermissionError):
        client.portal.call(agent._do, job, parse('{"do":"delete","path":"a.txt"}'))


def test_allow_writes_at_once_and_keeps_a_way_back(client, work, fake_llm, tmp_path):
    run = ended(client, start(client, work, fake_llm, [
        edit("a.txt", "zwei", "2"), '{"do":"rename","path":"a.txt","to":"sub"}', '{"do":"delete","path":"sub/a.txt"}',
        create("../x.txt", "x"), create(".env", "x"), finish(), OK], rights="allow"))
    assert [c["state"] for c in run["changes"]] == ["written"] * 3 and [c["kind"] for c in run["changes"]] == ["edit", "rename", "delete"]
    assert not (work / "a.txt").exists() and not (work / "sub" / "a.txt").exists() and not (work.parent / "x.txt").exists()
    assert (tmp_path / "Trash" / "a.txt").read_text() == "eins\n2\ndrei\n" and (work / ".env").read_text() == "TOKEN=1"
    assert [s["ok"] for s in run["steps"]] == [True, True, True, False, False, True, True]
    states = client.get("/api/agent/states").json()["states"]
    assert len(states) == 3 and {s["reason"]["kind"] for s in states} == {"allow"}
    first = states[-1]["id"]
    mark = client.get(f"/api/agent/states/{first}").json()["mark"]
    client.post(f"/api/agent/states/{first}/restore", json={"mark": mark})
    assert (work / "a.txt").read_text() == "eins\nzwei\ndrei\n"


@pytest.mark.parametrize("folder", ["", "..", "/etc", "{home}", "{work}/.git", "{studio}", "{work}/a.txt", "{work}/none"])
def test_only_folders_that_may_be_shared(client, work, fake_llm, folder, settings):
    (work / ".git").mkdir()
    path = folder.format(home=work.parent, work=work, studio=settings.home)
    assert client.post(RUNS, json={"folder": path, "goal": "x"}).status_code in (404, 422)
    assert client.get("/api/agent").json()["runs"] == []


def test_never_the_folder_of_studio(work, make_app, settings, monkeypatch):
    """Also what lies beside its data there, as the data from before a restore."""
    monkeypatch.setenv("STUDIO_WISSEN_ROOT", str(settings.home.parent))
    old = settings.home / "before-restore-2026-12-01-101010" / "chats"
    old.mkdir(parents=True)
    with TestClient(make_app(), base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        for folder in (settings.home, old):
            assert c.post(RUNS, json={"folder": str(folder), "goal": "x"}).status_code == 422
        rel = agent_files.Folder(settings.home.parent, c.app.state.studio.wissen.folders)
        with pytest.raises(agent_files.Refused) as error:
            rel.path(f"{settings.home.name}/{old.parent.name}")
        assert error.value.key == "agent.file.studio"


def test_secrets_are_named_and_not_read(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, ['{"do":"read","path":"key.pem"}', '{"do":"list"}', finish(), OK]))
    assert {(s["path"], s["why"]) for s in run["skipped"]} == {(".env", "hidden"), ("key.pem", "secret")}
    assert not run["steps"][0]["ok"] and "Schlüsseln" in run["steps"][0]["note"]
    assert "TOKEN" not in json.dumps(fake_llm.messages)


# ---- Proposals --------------------------------------------------------------------------------------
def test_the_agent_sees_its_own_proposals(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [
        edit("a.txt", "zwei", "neu"), '{"do":"search","text":"neu"}', edit("a.txt", "neu", "neuer"),
        '{"do":"rename","path":"a.txt","to":"b.txt"}', '{"do":"read","path":"a.txt"}', '{"do":"read","path":"b.txt"}',
        '{"do":"list"}', finish(), OK]))
    assert [(c["id"], c["rev"], c["kind"], c["source"], c["target"]) for c in run["changes"]] == [(1, 3, "rename", "a.txt", "b.txt")]
    results = [s["result"] for s in run["steps"]]
    assert "2: neu" in results[1] and "already proposed" in results[4] and "neuer" in results[5]
    assert "b.txt (new, proposed by you)" in results[6]
    run = client.post(f"{RUNS}/{run['id']}/decide", json={"accept": True, "changes": [{"id": 1, "rev": 3}]}).json()
    assert run["changes"][0]["state"] == "accepted" and (work / "b.txt").read_text() == "eins\nneuer\ndrei\n" and not (work / "a.txt").exists()


def test_a_proposal_taken_back(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [
        edit("a.txt", "zwei", "x"), edit("a.txt", "x", "zwei"), create("n.txt", "x"), '{"do":"delete","path":"n.txt"}', finish(), OK]))
    assert run["changes"] == []


def test_accept_only_some_places(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [
        edit("a.txt", "eins", "1") + "\n" + edit("a.txt", "drei", "3").split("\n", 1)[1], finish(), OK]))
    body = {"accept": True, "changes": [{"id": 1, "rev": 1, "leave_out": [[0, 1, 0, 1]]}]}
    run = client.post(f"{RUNS}/{run['id']}/decide", json=body).json()
    assert (work / "a.txt").read_text() == "eins\nzwei\n3\n"
    assert run["changes"][0]["partial"] is True and (run["changes"][0]["added"], run["changes"][0]["removed"]) == (1, 1)
    fake_llm.answers = [finish(), OK]
    client.post(f"{RUNS}/{run['id']}/continue", json={"text": "Weiter"})
    ended(client, run["id"])
    assert "only some places" in fake_llm.messages[-2][-1]["content"]


def test_a_number_is_never_used_again(client, work, fake_llm):
    """A withdrawn proposal and the next one: a click on the one that is still shown must not accept the other."""
    run = ended(client, start(client, work, fake_llm, [
        create("n.txt", "x"), '{"do":"delete","path":"n.txt"}', create("m.txt", "y"), finish(), OK]))
    assert [(c["id"], c["rev"], c["target"]) for c in run["changes"]] == [(2, 1, "m.txt")] and "last_change" not in run
    assert client.post(f"{RUNS}/{run['id']}/decide", json={"accept": True, "changes": [{"id": 1, "rev": 1}]}).status_code == 409


def test_a_line_end_inside_a_proposed_line(client, work, fake_llm):
    """The model writes \\r into its JSON: page and server have to count the same lines, or `leave_out` hits another place."""
    answer = json.dumps({"do": "edit", "path": "a.txt", "edits": [{"old": "eins", "new": "X1\rX2\r\nX3"}, {"old": "drei", "new": "3"}]})
    run = ended(client, start(client, work, fake_llm, [answer, create("n.txt", "a\rb"), finish(), OK]))
    assert client.get(f"{RUNS}/{run['id']}/changes/1").json()["after"] == "X1\nX2\nX3\nzwei\n3\n"
    assert client.get(f"{RUNS}/{run['id']}/changes/2").json()["after"] == "a\nb\n"
    body = {"accept": True, "changes": [{"id": 1, "rev": 1, "leave_out": [[2, 3, 4, 5]]}]}
    client.post(f"{RUNS}/{run['id']}/decide", json=body)
    assert (work / "a.txt").read_text() == "X1\nX2\nX3\nzwei\ndrei\n"


@pytest.mark.parametrize("rights", ["ask", "allow"])
def test_only_the_spelling_of_a_name(client, work, fake_llm, ignores_case, rights):
    run = ended(client, start(client, work, fake_llm, [
        '{"do":"rename","path":"a.txt","to":"A.txt"}', '{"do":"list"}', edit("A.txt", "zwei", "2"), finish(), OK], rights=rights))
    assert [s["ok"] for s in run["steps"]] == [True] * 5
    assert {(c["kind"], c["source"], c["target"]) for c in run["changes"]} >= {("rename", "a.txt", "A.txt")}
    if rights == "ask":
        assert [(c["id"], c["rev"]) for c in run["changes"]] == [(1, 2)] and "A.txt (new, proposed by you)" in run["steps"][1]["result"]
        client.post(f"{RUNS}/{run['id']}/decide", json={"accept": True, "changes": [{"id": 1, "rev": 2}]})
    assert [p.name for p in work.iterdir() if p.suffix == ".txt"] == ["A.txt"] and (work / "A.txt").read_text() == "eins\n2\ndrei\n"
    first = client.get("/api/agent/states").json()["states"][-1]["id"]
    mark = client.get(f"/api/agent/states/{first}").json()["mark"]
    assert client.post(f"/api/agent/states/{first}/restore", json={"mark": mark}).json()["problems"] == {}
    assert [p.name for p in work.iterdir() if p.suffix == ".txt"] == ["a.txt"] and (work / "a.txt").read_text() == "eins\nzwei\ndrei\n"


def test_search_under_the_proposed_spelling(client, work, fake_llm, ignores_case):
    run = ended(client, start(client, work, fake_llm, [
        '{"do":"rename","path":"a.txt","to":"A.txt"}', '{"do":"search","text":"zwei","path":"A.txt"}', edit("A.txt", "zwei", "2"),
        '{"do":"search","text":"2","path":"a.txt"}', '{"do":"search","text":"2"}', finish(), OK]))
    assert [run["steps"][n]["result"] for n in (1, 3, 4)] == ["A.txt\n  2: zwei", "A.txt\n  2: 2", "A.txt\n  2: 2"]


@pytest.mark.parametrize("to", ["SUB/b.txt", "SUB"])
def test_a_folder_is_not_renamed_by_a_file_in_it(client, work, fake_llm, ignores_case, to):
    (work / "sub" / "b.txt").write_text("b")
    run = ended(client, start(client, work, fake_llm, [f'{{"do":"rename","path":"sub/b.txt","to":"{to}"}}', finish(), OK]))
    assert not run["steps"][0]["ok"] and "sub: only files can be renamed or moved here, not folders" in run["steps"][0]["result"]
    assert "nicht bei Ordnern" in run["steps"][0]["note"] and run["changes"] == []


def test_renaming_a_folder(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, ['{"do":"rename","path":"sub","to":"Sub"}', finish(), OK]))
    assert "sub: only files can be renamed or moved here" in run["steps"][0]["result"] and run["changes"] == []


def test_a_folder_that_only_a_proposal_makes(client, work, fake_llm):
    (work / "p.jpg").write_bytes(b"\xff\xd8\x00")
    run = ended(client, start(client, work, fake_llm, [
        create("neu/a.txt", "Hallo"), '{"do":"list","path":"neu"}', '{"do":"search","text":"hallo","path":"neu"}',
        '{"do":"search","text":"zwei","path":"neu"}', '{"do":"rename","path":"a.txt","to":"neu/"}',
        '{"do":"rename","path":"p.jpg","to":"neu/tief/p.jpg"}', '{"do":"list","path":"neu/tief"}', '{"do":"search","text":"x","path":"neu/tief"}',
        '{"do":"list","path":"ne"}', '{"do":"search","text":"x","path":"ne"}', finish(), OK]))
    results = [s["result"] for s in run["steps"]]
    assert results[1] == "neu/a.txt (new, proposed by you)" and run["steps"][1]["note"] == "1 Eintrag"
    assert results[2] == "neu/a.txt\n  1: Hallo" and results[3].startswith("Nothing found")
    assert "neu/a.txt already exists" in results[4]  # into the folder, not a file called "neu"
    assert results[6] == "neu/tief/p.jpg (new, proposed by you)" and results[7].startswith("Nothing found")
    assert results[8] == results[9] == "Error: There is no ne."
    assert not (work / "neu").exists()


def test_a_file_changed_by_somebody_else_stays(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [edit("a.txt", "zwei", "2"), create("n.txt", "x"), finish(), OK]))
    (work / "a.txt").write_text("meins")
    body = {"accept": True, "changes": [{"id": 1, "rev": 1}, {"id": 2, "rev": 1}]}
    run = client.post(f"{RUNS}/{run['id']}/decide", json=body).json()
    assert [c["state"] for c in run["changes"]] == ["stale", "accepted"] and "jemand anders" in run["changes"][0]["error"]
    assert (work / "a.txt").read_text() == "meins" and (work / "n.txt").exists()
    assert client.post(f"{RUNS}/{run['id']}/decide", json={"accept": False, "changes": [{"id": 1, "rev": 1}]}).status_code == 200


def test_only_the_end_is_worth_a_notice(client, work, fake_llm, monkeypatch):
    bus, told = client.app.state.studio.bus, []
    real = bus.publish
    monkeypatch.setattr(bus, "publish", lambda event, data: (event == "agent" and told.append((data["status"], data.get("ended"))), real(event, data)))
    run_id = start(client, work, fake_llm, ['{"do":"read","path":"a.txt"}', edit("a.txt", "zwei", "ZWEI"), finish(), OK])
    run = ended(client, run_id)
    client.post(f"{RUNS}/{run_id}/decide", json={"accept": False, "changes": [{"id": run["changes"][0]["id"], "rev": run["changes"][0]["rev"]}]})
    # a decision of the person changes the run too, but the person knows about it
    assert told == [("working", False), ("done", True), ("done", False)]


def test_only_what_the_person_saw(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [edit("a.txt", "zwei", "2"), finish(), OK]))
    for body in ({"id": 1, "rev": 0}, {"id": 2, "rev": 1}, {"id": 1, "rev": 1, "leave_out": [[0, 9, 0, 1]]}):
        assert client.post(f"{RUNS}/{run['id']}/decide", json={"accept": True, "changes": [body]}).status_code == 409
    client.post(f"{RUNS}/{run['id']}/decide", json={"accept": False, "changes": [{"id": 1, "rev": 1}]})
    assert client.post(f"{RUNS}/{run['id']}/decide", json={"accept": True, "changes": [{"id": 1, "rev": 1}]}).status_code == 409
    assert (work / "a.txt").read_text() == "eins\nzwei\ndrei\n"


def test_comments_go_to_the_model(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [edit("a.txt", "zwei", "2"), finish(), OK]))
    fake_llm.answers = [edit("a.txt", "2", "zwo"), finish("Geändert."), OK]
    body = {"comments": [{"change": 1, "line": 2, "side": "new", "text": "Bitte\nals Wort"}]}
    assert client.post(f"{RUNS}/{run['id']}/continue", json=body).json()["status"] == "working"
    run = ended(client, run["id"])
    assert '- a.txt, line 2 ("2"): Bitte als Wort' in "".join(m["content"] for m in fake_llm.messages[-3])
    assert run["changes"][0]["rev"] == 2 and client.get(f"{RUNS}/{run['id']}/changes/1").json()["after"] == "eins\nzwo\ndrei\n"
    assert client.post(f"{RUNS}/{run['id']}/continue", json={"comments": [{"change": 9, "line": 1, "text": "x"}]}).status_code == 409


def test_an_edit_that_does_not_fit_is_tried_again(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [edit("a.txt", "vier", "4"), edit("a.txt", "drei", "3"), finish(), OK]))
    assert [s["ok"] for s in run["steps"]][:2] == [False, True] and "is not in the file" in run["steps"][0]["result"]


def test_the_whole_file_again(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, [
        create("a.txt", "alles neu"), '{"do":"read","path":"a.txt"}', create("a.txt", "alles neu"), finish(), OK]))
    assert [s["ok"] for s in run["steps"]][:3] == [False, True, True]
    assert [(c["kind"], c["added"], c["removed"]) for c in run["changes"]] == [("edit", 1, 3)]


def test_the_whole_file_only_after_all_of_it(client, work, fake_llm, monkeypatch):
    monkeypatch.setattr(folder_agent, "READ_LINES", 2)
    again = create("a.txt", "eins\nzwei\ndrei\nvier")
    run = ended(client, start(client, work, fake_llm, [
        '{"do":"read","path":"a.txt"}', again, '{"do":"read","path":"a.txt","from":3}', again, again.replace("vier", "fünf"), finish(), OK],
        rights="allow"))
    # after its own change the model still knows the file
    assert [s["ok"] for s in run["steps"]][:5] == [True, False, True, True, True]
    assert (work / "a.txt").read_text(encoding="utf-8") == "eins\nzwei\ndrei\nfünf\n"


def test_a_folder_that_is_gone_for_now(client, work, fake_llm):
    run_id = start(client, work, fake_llm, [create("n.txt", "x"), finish(), OK])
    change = ended(client, run_id)["changes"][0]
    body = {"accept": True, "changes": [{"id": change["id"], "rev": change["rev"]}]}
    work.rename(work.with_name("Away"))
    answer = client.post(f"{RUNS}/{run_id}/decide", json=body)
    assert answer.status_code == 409 and "Work" in answer.json()["detail"]
    work.with_name("Away").rename(work)
    assert client.post(f"{RUNS}/{run_id}/decide", json=body).json()["changes"][0]["state"] == "accepted"


def test_a_folder_replaced_by_a_link_while_the_run_rested(client, work, fake_llm, tmp_path):
    run_id = start(client, work, fake_llm, [finish(), OK])
    ended(client, run_id)
    other = tmp_path / "other"
    other.mkdir()
    (other / "a.txt").write_text("salary")
    work.rename(work.with_name("Away"))
    try:
        work.symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("no links on this system")
    fake_llm.answers = ['{"do":"read","path":"a.txt"}', '{"do":"list"}', '{"do":"search","text":"salary"}', finish(), OK]
    client.post(f"{RUNS}/{run_id}/continue", json={"text": "Lies weiter"})
    run = ended(client, run_id)
    assert run["status"] == "failed" and "Work" in run["reason"] and "salary" not in json.dumps([run, fake_llm.messages])


def test_other_kinds_of_files_can_be_moved(client, work, fake_llm):
    (work / "p.jpg").write_bytes(b"\xff\xd8\x00")
    run = ended(client, start(client, work, fake_llm, ['{"do":"rename","path":"p.jpg","to":"Bilder/p.jpg"}', finish(), OK]))
    assert run["changes"][0]["binary"] is True
    client.post(f"{RUNS}/{run['id']}/decide", json={"accept": True, "changes": [{"id": 1, "rev": 1}]})
    assert (work / "Bilder" / "p.jpg").read_bytes() == b"\xff\xd8\x00"


# ---- Word, Excel, PowerPoint and PDF -----------------------------------------------------------------
@pytest.fixture
def papers(work):
    (work / "Mietvertrag.docx").write_bytes(docx(par("Mietvertrag") + par("Die Kaution beträgt drei Monatsmieten.") + par("Wort " * 300 + "Ende.")))
    (work / "Mieten.xlsx").write_bytes(BOOK)
    (work / "sub" / "Nebenkosten.pdf").write_bytes(make_pdf(["Nebenkosten 2025", "Die Kaution bleibt."]))
    (work / "Scan.pdf").write_bytes(make_pdf([""]))
    (work / "Alt.docx").write_bytes(b"\xd0\xcf\x11\xe0 locked")
    (work / "Haus.jpg").write_bytes(b"\xff\xd8\x00")
    return work


def test_word_excel_and_pdf_are_read_and_searched(client, papers, fake_llm):
    run = ended(client, start(client, papers, fake_llm, [
        '{"do":"read","path":"Mietvertrag.docx"}', '{"do":"read","path":"Mieten.xlsx"}', '{"do":"read","path":"sub/Nebenkosten.pdf"}',
        '{"do":"search","text":"kaution"}', '{"do":"read","path":"Scan.pdf"}', '{"do":"list","path":""}', finish(), OK]))
    word, table, pdf, search, scan, around = (step["result"] for step in run["steps"][:6])
    assert "Die Kaution beträgt drei Monatsmieten." in word and "Ende." in word and "cut here" not in word  # a long paragraph is there as a whole
    assert "Büro" in table and "[Page 2]\nDie Kaution bleibt." in pdf
    assert "Mietvertrag.docx\n  3: Die Kaution" in search and "sub/Nebenkosten.pdf\n" in search
    # what the search could not look into, for the model and for the person
    assert "Scan.pdf: a scan without text" in search and "Alt.docx: locked with a password" in search and "Haus.jpg" in search
    assert run["steps"][3]["note"] == "2 Stellen in 2 Dateien; 3 Dateien ließen sich nicht durchsuchen"
    assert not run["steps"][4]["ok"] and "eingescannt" in run["steps"][4]["note"] and "a scan" in scan
    assert {s["path"]: s["why"] for s in run["skipped"]} == {
        ".env": "hidden", "key.pem": "secret", "Haus.jpg": "binary", "Scan.pdf": "scan", "Alt.docx": "locked"}
    # the model knows from the start what it can do with each file
    first, rules = fake_llm.messages[0][1]["content"], fake_llm.messages[0][0]["content"]
    assert "Mietvertrag.docx (" in first and first.count(", only read)") == 5 and first.count(", cannot be read)") == 1 and "never changed" in rules
    assert around.count(", only read)") == 4
    assert run["files"] == {"change": 1, "read": 5, "none": 1, "more": False} and run["skipped_more"] == 0
    assert (run["opened"], run["readable"]) == (3, 4) and "unreadable" not in run  # the scan and the locked file count no more
    # and the check hears what is missing
    closed = fake_llm.messages[-1][1]["content"].partition("Files that cannot be read:\n")[2].partition("\n\n")[0]
    assert set(closed.split("\n")) == {"key.pem", "Haus.jpg", "Scan.pdf", "Alt.docx"}


def test_keys_and_passwords_stay_closed_in_documents_too(client, work, fake_llm):
    key = "-----BEGIN RSA PRIVATE KEY-----"
    (work / "server.rtf").write_text(r"{\rtf1\ansi " + key + r"\par GEHEIM\par}")
    # the mark of the key stands where a long line is broken
    (work / "Zugang.docx").write_bytes(docx(par("w" * 980 + " " + key + " GEHEIM")))
    (work / "Passwörter.xlsx").write_bytes(BOOK)
    (work / "Brief.docx").write_bytes(docx(par("GEHEIM ist hier nur ein Wort")))
    run = ended(client, start(client, work, fake_llm, [
        '{"do":"read","path":"server.rtf"}', '{"do":"read","path":"Zugang.docx"}', '{"do":"read","path":"Passwörter.xlsx"}',
        '{"do":"search","text":"geheim|büro"}', '{"do":"read","path":"server.rtf"}', finish(), OK]))
    steps = run["steps"]
    assert [step["ok"] for step in steps[:5]] == [False, False, False, True, False]
    assert all("looks like a file with keys or passwords" in steps[n]["result"] for n in (0, 1, 2, 4))
    assert "Brief.docx" in steps[3]["result"] and "server.rtf" not in steps[3]["result"] and "Zugang.docx" not in steps[3]["result"]
    assert "PRIVATE KEY" not in str(fake_llm.messages) and "Büro" not in str(fake_llm.messages)
    assert {row["path"] for row in run["skipped"] if row["why"] == "secret"} == {"key.pem", "server.rtf", "Zugang.docx", "Passwörter.xlsx"}


@pytest.mark.parametrize("note, de, en", [
    (["agent.step.search", {"n": 1, "files": 1, "left": 0}], "1 Stelle in 1 Datei", "1 place in 1 file"),
    (["agent.step.search_left", {"n": 3, "files": 1, "left": 1}], "3 Stellen in 1 Datei; 1 Datei ließ sich nicht durchsuchen",
     "3 places in 1 file; 1 file could not be searched"),
    (["agent.step.search_rest", {"n": 0, "files": 0, "left": 2}], "0 Stellen in 0 Dateien; 2 Dateien sind noch nicht gelesen",
     "0 places in 0 files; 2 files are still to be read"),
    (["agent.step.search_early", {"n": 50, "files": 2}], "50 Stellen in 2 Dateien; es kann noch mehr geben", "50 places in 2 files; there may be more"),
    (["agent.step.plan", {"n": 1}], "Plan mit 1 Aufgabe", "Plan with 1 task"), (["agent.step.tasks", {"n": 2}], "2 Aufgaben", "2 tasks"),
])
def test_what_a_step_says_has_its_singular(note, de, en):
    for lang, text in (("de", de), ("en", en)):
        with i18n.use_lang(lang):
            assert folder_agent._localized(note) == text


@pytest.mark.parametrize("rights", ["ask", "allow"])
def test_the_count_at_the_end_is_about_the_files_of_the_start(client, papers, fake_llm, rights):
    (papers / "Zugang.txt").write_text("-----BEGIN PRIVATE KEY-----\nabc\n")  # shows only when it is opened
    run = ended(client, start(client, papers, fake_llm, [
        '{"do":"read","path":"a.txt"}', create("Übersicht.md", "Eins"), '{"do":"read","path":"Übersicht.md"}',
        '{"do":"rename","path":"Mietvertrag.docx","to":"Vertrag.docx"}', '{"do":"read","path":"Vertrag.docx"}',
        '{"do":"rename","path":"a.txt","to":"b.txt"}', '{"do":"read","path":"b.txt"}',
        '{"do":"rename","path":"Scan.pdf","to":"Bild.pdf"}', '{"do":"read","path":"Bild.pdf"}', '{"do":"search","text":"kaution"}',
        '{"do":"read","path":"Zugang.txt"}', '{"do":"read","path":"Haus.jpg"}', '{"do":"read","path":"key.pem"}', finish(), OK], rights=rights))
    assert [step["ok"] for step in run["steps"][:14]] == [True] * 8 + [False, True, False, False, False, True]
    assert run["files"]["change"] + run["files"]["read"] == 7 and (run["opened"], run["readable"]) == (2, 4)
    if rights == "ask":
        client.post(f"{RUNS}/{run['id']}/decide", json={"accept": True, "changes": [{"id": c["id"], "rev": c["rev"]} for c in run["changes"]]})
    fake_llm.answers = ['{"do":"read","path":"Übersicht.md"}', '{"do":"read","path":"b.txt"}', '{"do":"read","path":"Mieten.xlsx"}', finish(), OK]
    client.post(f"{RUNS}/{run['id']}/continue", json={"text": "Lies weiter"})
    run = ended(client, run["id"])
    assert all(step["ok"] for step in run["steps"][-4:]) and (run["opened"], run["readable"]) == (3, 4)


def test_word_excel_and_pdf_are_never_written(client, papers, fake_llm):
    before = {path.name: path.read_bytes() for path in papers.iterdir() if path.is_file()}
    run = ended(client, start(client, papers, fake_llm, [
        '{"do":"read","path":"Mietvertrag.docx"}', edit("Mietvertrag.docx", "Mietvertrag", "Vertrag"), create("Mietvertrag.docx", "Neu"),
        create("Neu.pdf", "Neu"), create("Neu.odt", "Neu"), '{"do":"rename","path":"a.txt","to":"a.docx"}',
        '{"do":"rename","path":"Mietvertrag.docx","to":"Vertrag Meier.docx"}', '{"do":"search","text":"kaution"}',
        '{"do":"read","path":"Vertrag Meier.docx"}', finish(), OK], rights="allow"))
    assert [step["ok"] for step in run["steps"][:9]] == [True, *[False] * 5, True, True, True]
    assert run["steps"][1]["note"] == "Mietvertrag.docx kann der Agent nur lesen, nicht ändern."
    assert "schreibt nur Textdateien" in run["steps"][3]["note"] and "only text files can be written" in run["steps"][5]["result"]
    assert "Vertrag Meier.docx\n  3: Die Kaution" in run["steps"][7]["result"] and "Kaution" in run["steps"][8]["result"]
    assert (papers / "Vertrag Meier.docx").read_bytes() == before.pop("Mietvertrag.docx")
    assert all((papers / name).read_bytes() == data for name, data in before.items()) and not (papers / "Neu.pdf").exists()


def test_a_proposed_new_name_of_a_word_file_is_searched_and_read(client, papers, fake_llm):
    run = ended(client, start(client, papers, fake_llm, [
        '{"do":"rename","path":"Mietvertrag.docx","to":"Vertrag.docx"}', '{"do":"search","text":"kaution"}',
        '{"do":"read","path":"Vertrag.docx"}', '{"do":"read","path":"Mietvertrag.docx"}', finish(), OK]))
    assert "Vertrag.docx\n  3: Die Kaution" in run["steps"][1]["result"] and "Mietvertrag.docx\n" not in run["steps"][1]["result"]
    assert "Kaution" in run["steps"][2]["result"] and not run["steps"][3]["ok"] and run["changes"][0]["binary"] is True


def test_a_search_goes_on_with_the_files_it_did_not_get_to(client, papers, fake_llm, monkeypatch):
    monkeypatch.setattr(folder_agent, "SEARCH_DOCUMENTS_SECONDS", -1.0)

    def with_time():
        monkeypatch.setattr(folder_agent, "SEARCH_DOCUMENTS_SECONDS", 60.0)
        return '{"do":"search","text":"kaution"}'

    run = ended(client, start(client, papers, fake_llm, ['{"do":"search","text":"kaution"}', with_time, with_time, finish(), OK]))
    assert "5 files are not read yet" in run["steps"][0]["result"] and "noch nicht gelesen" in run["steps"][0]["note"]
    assert "Mietvertrag.docx\n" in run["steps"][1]["result"]
    assert "Noch einmal derselbe Schritt" in run["steps"][2]["note"]  # this time there is nothing left to read


def test_stopping_while_a_document_is_read(client, papers, fake_llm, monkeypatch):
    import asyncio

    cancelled = threading.Event()

    async def slow(*_args, **_kwargs):
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.set()

    monkeypatch.setattr(folder_agent, "extract_isolated", slow)
    run_id = start(client, papers, fake_llm, ['{"do":"search","text":"kaution"}'])
    wait_for(lambda: fake_llm.messages and not fake_llm.answers)
    time.sleep(0.4)
    client.post(f"{RUNS}/{run_id}/stop")
    assert ended(client, run_id)["status"] == "stopped" and cancelled.wait(2)


def test_what_the_agent_can_do_in_a_folder_is_known_before_the_start(client, papers, fake_llm):
    (papers / "Film.xyz").write_bytes(b"\x00\x01\x02")
    (papers / "Brief").write_text("Hallo", encoding="utf-8")
    found = client.get("/api/agent/folder", params={"path": str(papers)})
    assert found.json() == {"change": 2, "read": 5, "none": 2, "names": ["Film.xyz", "Haus.jpg"], "more": False}
    assert client.get("/api/agent/folder", params={"path": str(papers.parent / "nirgends")}).status_code == 404
    assert not fake_llm.messages


def test_an_older_windows_text_says_so(client, work, fake_llm):
    (work / "alt.txt").write_bytes("Schlüssel für Groß\r\n".encode("cp1252"))
    run = ended(client, start(client, work, fake_llm, ['{"do":"read","path":"alt.txt"}', edit("alt.txt", "Schlüssel", "Ein Schlüssel"), finish(), OK], rights="allow"))
    assert run["steps"][0]["note"] == "Zeilen 1 bis 1 von 1, gelesen als ältere Windows-Textdatei"
    assert (work / "alt.txt").read_bytes() == "Ein Schlüssel für Groß\r\n".encode("cp1252")


# ---- Which tasks are done ---------------------------------------------------------------------------
PLAN = '{"do":"tasks","tasks":["Lesen","Leere Datei entfernen","Bericht"]}'


@pytest.mark.parametrize("answer, states", [
    (OK, [("done", None), ("open", True), ("open", True)]),
    ('{"reached": true, "reason": "Alles da.", "open": [2]}', [("done", None), ("open", None), ("done", None)]),
    ('{"reached": true, "reason": "Alles da.", "open": []}', [("done", None)] * 3),
    ('{"reached": true, "reason": "Alles da.", "open": [7]}', [("done", None), ("open", True), ("open", True)]),
])
def test_a_task_nobody_worked_on_is_not_ticked_off(client, work, fake_llm, answer, states):
    run = ended(client, start(client, work, fake_llm, [PLAN, '{"do":"read","path":"a.txt","task":1}', finish(), answer]))
    assert [(t["state"], t.get("unsure")) for t in run["tasks"]] == states
    assert "2. Leere Datei entfernen" in fake_llm.messages[-1][1]["content"]


# ---- Model trouble ----------------------------------------------------------------------------------
def test_a_model_that_cannot_do_it(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, ["Gerne!", "Ich schaue nach.", '{"do":"shell","command":"rm -rf"}']))
    assert run["status"] == "failed" and "größeres Chatmodell" in run["reason"] and tools(run) == ["unclear"] * 3
    assert "There is no action \\\"shell\\\"" in json.dumps(run["steps"][2]["result"])


def test_an_unusable_answer_is_not_kept(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, ["Gerne!", '{"do":"list"}', finish(), OK]))
    assert run["status"] == "done" and "This cannot be used" in fake_llm.messages[1][-1]["content"]
    assert "Gerne!" not in json.dumps(fake_llm.messages[2])


def test_the_same_step_again_and_again(client, work, fake_llm):
    run = ended(client, start(client, work, fake_llm, ['{"do":"list"}'] * 3 + ['{"reached": false, "reason": "nichts"}'], rounds=1))
    assert tools(run) == ["list"] * 3 + ["check"] and "denselben Schritt" in run["reason"]


def test_step_limit(client, work, fake_llm, monkeypatch):
    monkeypatch.setattr(folder_agent, "STEPS_MAX", 4)
    answers = [json.dumps({"do": "search", "text": str(n)}) for n in range(4)] + ['{"reached": false, "reason": "zu viel"}']
    run = ended(client, start(client, work, fake_llm, answers, rounds=6))
    assert tools(run) == ["search"] * 4 + ["check"] and "4 Schritten" in run["reason"] and run["check"]["reached"] is False
    assert "Only a few steps are left" in json.dumps(fake_llm.messages[3])


def test_the_hint_to_finish_is_never_skipped(client, work, fake_llm, monkeypatch):
    monkeypatch.setattr(folder_agent, "STEPS_MAX", 6)
    not_now = '{"do":"plan","tasks":["x"]}'
    answers = ['{"do":"list"}', '{"do":"read","path":"a.txt"}', not_now, "Gerne!", "Gleich!", '{"do":"search","text":"1"}', finish("Halb fertig."), OK]
    run = ended(client, start(client, work, fake_llm, answers))
    assert tools(run) == ["list", "read", "unclear", "unclear", "unclear", "search", "finish", "check"] and run["report"] == "Halb fertig."
    assert "Only a few steps are left" in json.dumps(fake_llm.messages[6])


def test_no_more_steps_than_agreed_in_another_round(client, work, fake_llm, monkeypatch):
    monkeypatch.setattr(folder_agent, "STEPS_MAX", 3)
    no = '{"reached": false, "reason": "Es fehlt etwas."}'
    run = ended(client, start(client, work, fake_llm, ['{"do":"list"}', '{"do":"read","path":"a.txt"}', finish(), no, no], rounds=6))
    assert tools(run) == ["list", "read", "finish", "check", "check"] and "3 Schritten" in run["reason"]


def test_long_answers_go_on(client, work, fake_llm):
    whole = create("n.txt", "\n".join(map(str, range(50))))
    run = ended(client, start(client, work, fake_llm, [(whole[:60], "length"), whole[60:], finish(), OK]))
    assert fake_llm.calls[1]["prompt"].endswith(whole[:60]) and run["changes"][0]["added"] == 50


def test_the_conversation_stays_small(tmp_path):
    job = folder_agent.Job(tmp_path, {}, [{"role": "system", "content": "s"}, {"role": "user", "content": "goal"}])
    for n in range(20):
        job.history += [{"role": "assistant", "content": f'{{"do":"read","path":"{n}"}}'}, {"role": "user", "content": f"file {n}\n" + "word " * 1000}]
    job.condense(10_000)
    size = sum(folder_agent.text_tokens(m["content"]) for m in job.history)
    assert size < 7000 and job.history[1]["content"] == "goal" and job.history[-1]["content"].startswith("file 19\nword word")
    assert len(job.history[-1]["content"]) > 4000 and "(shortened" in job.history[3]["content"]
    assert [m["role"] for m in job.history[2:]] == ["assistant", "user"] * 20
    before = json.dumps(job.history)
    job.condense(10_000)
    assert json.dumps(job.history) == before


# ---- Following a run ----------------------------------------------------------------------------------
def test_events_can_be_resumed(client, work, fake_llm):
    fake_llm.gate = threading.Event()
    run_id = start(client, work, fake_llm, ['{"do":"list"}', finish(), OK])
    run = client.get(f"{RUNS}/{run_id}").json()
    assert run["active"] and run["stream"]
    assert client.post(RUNS, json={"folder": str(work), "goal": "zweiter"}).status_code == 409
    assert client.delete(f"{RUNS}/{run_id}").status_code == 409
    fake_llm.gate.set()
    ended(client, run_id)
    with client.stream("GET", f"{RUNS}/{run_id}/events?stream={run['stream']}&after=0") as answer:
        events = read_sse(answer)
    assert [d["tool"] for e, d in events if e == "step"] == ["list", "finish", "check"]
    assert events[-1][0] == "state" and events[-1][1]["status"] == "done"
    with client.stream("GET", f"{RUNS}/{run_id}/events?stream={run['stream']}&after={len(events) - 1}") as answer:
        assert read_sse(answer) == events[-1:]
    assert client.get(f"{RUNS}/{run_id}/events?stream=other").status_code == 404


def test_stop_and_go_on(client, work, fake_llm):
    fake_llm.gate = threading.Event()
    run_id = start(client, work, fake_llm, ['{"do":"list"}'])
    wait_for(lambda: fake_llm.loaded)
    client.post(f"{RUNS}/{run_id}/stop")
    fake_llm.gate.set()
    run = ended(client, run_id)
    assert run["status"] == "stopped" and run["reason"] is None
    fake_llm.answers = [create("n.txt", "x"), finish(), OK]
    client.post(f"{RUNS}/{run_id}/continue", json={})
    run = ended(client, run_id)
    assert run["status"] == "done" and len(run["changes"]) == 1


def test_a_wish_while_it_works(client, work, fake_llm):
    fake_llm.gate = threading.Event()
    run_id = start(client, work, fake_llm, [finish("Ohne Wunsch"), finish("Mit Wunsch"), OK])
    assert client.post(f"{RUNS}/{run_id}/continue", json={}).status_code == 422
    assert client.post(f"{RUNS}/{run_id}/continue", json={"text": "Auch die Notiz"}).json()["waiting_wishes"] == 1
    fake_llm.gate.set()
    run = ended(client, run_id)
    assert run["report"] == "Mit Wunsch" and tools(run) == ["finish", "finish", "check"] and "Auch die Notiz" in run["goal"]
    assert "Auch die Notiz" in fake_llm.messages[-1][1]["content"]


@pytest.mark.parametrize("verdict", [OK, '{"reached": false, "reason": "Es fehlt etwas."}'])
def test_a_wish_during_the_check(client, work, fake_llm, verdict):
    """The status says "checking" then: the wish must not wait for ever."""
    def check():
        run = client.get("/api/agent").json()["runs"][0]
        assert run["status"] == "checking"
        assert client.post(f"{RUNS}/{run['id']}/continue", json={"text": "Auch die Notiz"}).status_code == 200
        return verdict

    run = ended(client, start(client, work, fake_llm, [finish("Ohne Wunsch"), check, finish("Mit Wunsch"), OK], rounds=1))
    assert run["report"] == "Mit Wunsch" and run["waiting_wishes"] == 0 and run["check"]["reached"] and run["status"] == "done"
    assert tools(run) == ["finish", "check", "finish", "check"] and "The person says: Auch die Notiz" in fake_llm.messages[2][-1]["content"]


def test_no_to_the_plan(client, work, fake_llm):
    run_id = start(client, work, fake_llm, ['{"do":"plan","tasks":["a"]}'], plan_first=True)
    ended(client, run_id)
    assert client.post(f"{RUNS}/{run_id}/continue", json={"text": "x"}).status_code == 409
    run = client.post(f"{RUNS}/{run_id}/plan", json={"action": "discard"}).json()
    assert run["status"] == "stopped" and client.post(f"{RUNS}/{run_id}/plan", json={"action": "start"}).status_code == 409
    fake_llm.answers = ['{"do":"plan","tasks":["b"]}']
    client.post(f"{RUNS}/{run_id}/continue", json={"text": "Lieber anders"})
    run = ended(client, run_id)
    assert run["status"] == "plan" and run["plan"] == "1. b" and "Lieber anders" in fake_llm.last


# ---- Kept runs --------------------------------------------------------------------------------------
def test_runs_stay_after_a_restart(work, settings, fake_llm, fake_engine, make_app):
    def open_app():
        return TestClient(make_app(), base_url="http://localhost:8790", client=("127.0.0.1", 50000), headers={"X-Cloudfree-Lang": "de"})

    with open_app() as client:
        run_id = start(client, work, fake_llm, [edit("a.txt", "zwei", "2"), finish(), OK])
        ended(client, run_id)
        fake_llm.gate = threading.Event()
        cut_off = start(client, work, fake_llm, [finish()])
        fake_llm.gate.set()
    path = settings.data_path("agent") / "runs" / cut_off / "run.json"
    data = json.loads(path.read_text("utf-8"))
    path.write_text(json.dumps({**data, "status": "working"}), "utf-8")
    (path.parent.parent / "0123456789ab").mkdir()
    (path.parent.parent / "0123456789ab" / "run.json").write_text("{broken")
    fake_llm.gate = None
    with open_app() as client:
        rows = client.get("/api/agent").json()["runs"]
        assert {r["id"] for r in rows} == {run_id, cut_off} and [r["open"] for r in rows if r["id"] == run_id] == [1]
        run = client.get(f"{RUNS}/{cut_off}").json()
        assert run["status"] == "stopped" and "beendet" in run["reason"]
        run = client.post(f"{RUNS}/{run_id}/decide", json={"accept": True, "changes": [{"id": 1, "rev": 1}]}).json()
        assert (work / "a.txt").read_text() == "eins\n2\ndrei\n"
        fake_llm.answers = [finish("Weiter"), OK]
        client.post(f"{RUNS}/{run_id}/continue", json={})
        assert ended(client, run_id)["report"] == "Weiter"
        assert "zwei" in fake_llm.messages[-2][2]["content"]  # it still knows what it did
        assert client.delete(f"{RUNS}/{run_id}").status_code == 204 and client.get(f"{RUNS}/{run_id}").status_code == 404
        assert not (settings.data_path("agent") / "runs" / run_id).exists() and (work / "a.txt").exists()


def test_only_the_last_runs_stay(client, work, fake_llm, monkeypatch):
    monkeypatch.setattr(folder_agent, "RUNS_KEPT", 2)
    with_proposal = start(client, work, fake_llm, [edit("a.txt", "zwei", "2"), finish(), OK])
    ended(client, with_proposal)
    ids = [with_proposal]
    for _ in range(2):
        ids.append(start(client, work, fake_llm, [finish(), OK]))
        ended(client, ids[-1])
    assert [r["id"] for r in client.get("/api/agent").json()["runs"]] == [ids[2], with_proposal]


def test_a_new_run_stays_beside_open_proposals(client, work, fake_llm, monkeypatch):
    monkeypatch.setattr(folder_agent, "RUNS_KEPT", 2)
    ids = []
    for n in range(3):
        ids.append(start(client, work, fake_llm, [create(f"{n}.txt", "x"), finish(), OK]))
        assert ended(client, ids[-1])["status"] == "done"
    assert [r["id"] for r in client.get("/api/agent").json()["runs"]] == [ids[2], ids[1]]


# ---- Enterprise ------------------------------------------------------------------------------------
def test_not_in_enterprise(monkeypatch):
    from studio_server import enterprise

    monkeypatch.setattr(enterprise, "managed", lambda: True)
    monkeypatch.setattr(enterprise, "policy", lambda: {})
    for path in ("/api/agent", "/api/agent/runs", "/api/agent/states/1", "/API/Agent/", "/api/preview/page"):
        assert enterprise.blocked("GET", path) and enterprise.blocked("POST", path)
    monkeypatch.setattr(enterprise, "managed", lambda: False)
    assert not enterprise.blocked("GET", "/api/agent")


# ---- What the model writes ---------------------------------------------------------------------------
@pytest.mark.parametrize("answer,do,args", [
    ('{"do":"read","path":"a"}', "read", {"path": "a"}),
    ('```json\n{"do": "read", "path": "a",}\n```', "read", {"path": "a"}),
    ('I look: {"action":"read_file","path":"a"} and then', "read", {"path": "a"}),
    ('<tool_call>\n{"name": "read", "arguments": {"path": "a"}}\n</tool_call>', "read", {"path": "a"}),
    ('{"note":1} {"tool":"ls","parameters":{"path":"x"}}', "list", {"path": "x"}),
    ('{"do":"finish","report":"two\nlines"}', "finish", {"report": "two\nlines"}),
])
def test_forms_of_an_action(answer, do, args):
    action = parse(answer)
    assert action.do == do and {k: action.args[k] for k in args} == args


def test_changes_as_fields():
    action = parse('{"do":"edit","path":"a","edits":[{"search":"x\\n","replace":"y"},{"old":"z","new":""}]}')
    assert [b.splits for b in action.blocks] == [[(["x"], ["y"])], [(["z"], [])]]
    assert parse('{"do":"create","path":"a","content":"x\\ny"}').content == "x\ny"
    assert parse('```json\n{"do":"create","path":"a"}\n```\n```html\n<p>\n```').content == "<p>\n"


@pytest.mark.parametrize("answer", ["", "{}", "{", '{"do":"run"}', '{"do":"read"}', '{"do":"edit","path":"a"}', '{"do":"create","path":"a"}',
                                    '{"do":"rename","path":"a"}', '{"do":"search"}', '{"do":"finish"}', '{"do":"tasks"}',
                                    '{"do":"plan"}\n- a\n- b', '- a\n{"do":"tasks","tasks":[""]}\n- b', '{"do":"finish"} All done.'])
def test_what_is_no_action(answer):
    with pytest.raises(EditError):
        parse(answer)


def test_stops_as_soon_as_the_answer_is_complete():
    def read_until(answer):
        watch = Watch()
        for n, char in enumerate(answer):
            if watch.feed(char):
                return answer[:n + 1]
        return None

    assert read_until('{"do":"list"}\nResult: I made this up') == '{"do":"list"}'
    assert read_until(create("a", "x") + "\nNow the next") == create("a", "x")
    assert read_until(edit("a", "x", "y") + "\n\nNow I read:\n{") == edit("a", "x", "y") + "\n\nNow I read:\n"
    assert read_until(edit("a", "x", "y") + "\n" + edit("a", "z", "y").split("\n", 1)[1] + "\n") is None


def test_an_answer_full_of_braces_takes_no_time():
    """`feed` runs for every token between all other work of the server."""
    began = time.monotonic()
    for token in ("{a}", '{"a}', '{"a":{"b"}', "}", '{"a":1,,}'):
        watch = Watch()
        assert not any(watch.feed(token) for _ in range(16_000))
        with pytest.raises(EditError):
            parse(watch.text)
        assert parse_verdict(watch.text) is None
    watch = Watch()
    assert not watch.feed('{"do":"create","path":"a"}') and not any(watch.feed(f"line {n}\n") for n in range(16_000))
    assert watch.feed(">>>>>>> END")
    watch = Watch()
    assert not watch.feed('{"do":"edit","path":"a"}\n<<<<<<< SEARCH\n') and not any(watch.feed(f"line {n}\n") for n in range(16_000))
    assert time.monotonic() - began < 20


def test_finds_the_action_after_other_braces():
    for before in ("{a} ", '{"a": 1} ', '{"a} ', '{"a": [1,], } ', "function() { return {} } ", '{"x": "\\\\"} '):
        answer = before + '{"do":"read","path":"a{\\"}b",}'
        assert parse(answer).args == {"path": 'a{"}b'}
        watch = Watch()
        assert [n for n, char in enumerate(answer) if watch.feed(char)][:1] == ([len(answer) - 1] if before != '{"a} ' else [])
    # commas too many in what follows the object belong to the contents
    assert parse('{"do":"create","path":"a",}\n<<<<<<< CONTENT\nx = [1,]\ny = {2,}\n>>>>>>> END').content == "x = [1,]\ny = {2,}\n"
    assert parse("[" * 100_000 + '{"do":"list"}').do == "list"
    with pytest.raises(EditError):
        parse('{"a":' * 100_000)


def test_the_check_of_a_large_file_takes_no_time(client, tmp_path):
    lines = [str(n % 101) for n in range(600_000)]
    after = [*lines]
    after[5], after[-5] = "first", "second"
    job = folder_agent.Job(tmp_path, {"changes": [{"id": 1, "kind": "edit", "state": "proposed", "source": "a.txt", "target": "a.txt"}]})
    (tmp_path / "change-1.json").write_text(json.dumps({"before": "\n".join(lines), "after": "\n".join(after)}))
    began = time.monotonic()
    text = client.app.state.studio.folder_agent._changes_text(job)
    assert "-5\n+first" in text and "+second" in text and len(text) < 400 and time.monotonic() - began < 15
    (tmp_path / "change-1.json").write_text(json.dumps({"before": "\n".join(lines), "after": "\n".join(f"new {n}" for n in range(600_000))}))
    assert "(600000 lines new, 600000 lines gone)" in client.app.state.studio.folder_agent._changes_text(job)
    assert time.monotonic() - began < 30


def test_verdict():
    assert parse_verdict('```json\n{"reached": false, "reason": "a\nb"}\n```') == (False, "a b")
    assert parse_verdict('{"reached": "true"}') is None and parse_verdict("reached") is None


def test_tasks_of_a_plan():
    assert tasks_of("Erst schauen.\n1. Eins\n- Zwei\n* [ ] Drei\n\nNotiz") == ["Eins", "Zwei", "Drei"]
    assert tasks_of("Eins\n\nZwei") == ["Eins", "Zwei"] and tasks_of(" \n") == []
    assert plan_text(["a", "b"], " c ") == "1. a\n2. b\n\nc"
    assert len(tasks_of("\n".join(f"- {n}" for n in range(30)))) == agent_protocol.TASKS_MAX


def test_counts():
    assert counts("a\nb\nc", "a\nB\nc\nd") == (2, 1) and counts("", "a\n") == (1, 0) and counts("a", "a") == (0, 0)
