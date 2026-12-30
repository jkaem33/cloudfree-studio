"""A due schedule behind a long row of pictures or clips: it waits for a while, then it takes a place in the queue."""
import os
import time

import pytest

from conftest import wait_for
from studio_server.schedules import TURN_SECONDS
from studio_server.workbench import Holder
from test_schedule_runs import add, answers, change, tick, view
from test_schedule_times import client, home, tasks  # noqa: F401 - fixtures

LONG = TURN_SECONDS + 5
JOB = {"prompt": "A lighthouse", "width": 1024, "height": 1024}


@pytest.fixture
def studio(client):  # noqa: F811
    studio = client.app.state.studio
    studio.local_api.check_model = lambda *args, **kw: 0  # as if a chat model were installed
    return studio


@pytest.fixture
def clips(studio):
    """An ordered clip that has not started yet; the worker does not know about it."""
    studio.videos.rows["c"] = {"id": "c", "kind": "clip", "state": "waiting", "size": "832x512", "created_at": "2026"}
    yield studio.videos.rows
    studio.videos.rows.clear()


def test_a_schedule_that_waited_long_enough_comes_after_the_running_picture(client, tasks, studio, fake_engine, log):  # noqa: F811
    fake_engine.configure(hold_at=1)
    jobs = [client.post("/api/jobs", json=JOB).json()["id"] for _ in range(3)]
    wait_for(lambda: fake_engine.holding)
    uid = add(client, tasks, steps=["One", "Two"])
    tick(client, tasks)
    assert view(client, uid)["waiting"] == "busy" and not view(client, uid)["history"]  # not yet

    change(tasks, uid, next=time.time() - LONG)
    holds, infer = [], tasks.infer

    async def watched(*args):
        answer = await infer(*args)
        holds.append(studio.jobs.get(jobs[1])["hold_kind"])
        return answer

    tasks.infer = watched
    run = client.portal.start_task_soon(tasks.tick)
    wait_for(lambda: studio.workbench.waiting)
    row = view(client, uid)
    assert row["running"] and row["waiting"] == "next"
    assert log.count("engine.run") == 1 and "llm.load" not in log  # the picture goes on
    fake_engine.release()
    run.result(20)
    wait_for(lambda: all(client.get(f"/api/jobs/{j}").json()["state"] == "fertig" for j in jobs), 20)
    # both steps in one go: the models change places once, not after every step
    assert log == ["engine.run", "llm.load", "llm.generate", "llm.generate", "llm.unload", "engine.run", "engine.run"]
    assert holds[-1] == "ablauf" and studio.jobs.get(jobs[1])["hold"] is None
    assert view(client, uid)["history"][0]["text"] and not studio.workbench.turn


def test_an_answer_that_runs_is_finished_first(client, tasks, studio, fake_llm):  # noqa: F811
    client.portal.call(studio.workbench.acquire, Holder("text", "answer"))
    uid = add(client, tasks)
    change(tasks, uid, next=time.time() - LONG)
    run = client.portal.start_task_soon(tasks.tick)
    wait_for(lambda: studio.workbench.waiting)
    assert not fake_llm.calls
    client.portal.call(studio.workbench.release)
    run.result(20)
    assert view(client, uid)["history"][0]["text"]


@pytest.mark.parametrize("why", ["paused", "battery"])
def test_waiting_long_does_not_help_against_another_reason(client, tasks, studio, why):  # noqa: F811
    calls = answers(tasks, {"text": "x"})
    uid = add(client, tasks)
    change(tasks, uid, next=time.time() - LONG)
    studio.jobs.user_paused = why == "paused"
    if why == "battery":
        studio.betrieb.power = {**studio.betrieb.power, "source": "akku"}
        studio.betrieb.power_reader = None
    tick(client, tasks)
    assert not calls and view(client, uid)["waiting"] == why


def test_between_two_schedules_the_queue_has_its_turn(client, tasks, studio, clips):  # noqa: F811
    calls = answers(tasks, {"text": "x"})
    first, second = add(client, tasks, steps=["first"]), add(client, tasks, steps=["second"])
    change(tasks, first, next=time.time() - 2 * LONG)
    change(tasks, second, next=time.time() - LONG)
    for _ in range(3):
        tick(client, tasks)
    assert [c[0] for c in calls] == ["first"] and view(client, second)["waiting"] == "busy"
    client.portal.call(studio.workbench.acquire, Holder("bild", "clip"))
    tick(client, tasks)  # behind the clip that runs now
    client.portal.call(studio.workbench.release)
    assert [c[0] for c in calls] == ["first", "second"]


def test_a_queue_that_does_not_go_on_holds_no_schedule_back(client, tasks, studio, clips):  # noqa: F811
    calls = answers(tasks, {"text": "x"})
    first, second = add(client, tasks, steps=["first"]), add(client, tasks, steps=["second"])
    change(tasks, first, next=time.time() - 60)
    tick(client, tasks)
    tick(client, tasks)
    assert len(calls) == 1
    tasks.ended -= TURN_SECONDS
    tick(client, tasks)
    assert len(calls) == 2
    # and without anything in the queue they follow each other
    change(tasks, first, next=time.time() - 60)
    change(tasks, second, next=time.time() - 50)
    clips.clear()
    tick(client, tasks)
    tick(client, tasks)
    assert len(calls) == 4


def test_a_new_file_waits_no_longer_than_that_either(client, tasks, studio, home):  # noqa: F811
    calls = answers(tasks, {"text": "x"})
    uid = add(client, tasks, due=False, minutes=None, text="", watch={"folder": str(home / "In"), "types": ["text"]})
    studio.workbench.holder = Holder("bild", "clip")

    def look():
        tasks.inbox.looked.clear()
        tick(client, tasks)

    look()
    assert view(client, uid)["waiting"] is None  # nothing new: nothing waits
    path = home / "In" / "note.txt"
    path.write_text("Hello", encoding="utf-8")
    os.utime(path, (1, 1))
    look()
    look()
    assert not calls and view(client, uid)["waiting"] == "busy" and "file" not in tasks.read()[0]
    tasks.arrivals[uid]["note.txt"] -= TURN_SECONDS
    look()
    assert [c[1] for c in calls] == ["Hello"] and view(client, uid)["history"][0]["file"] == "note.txt"
    studio.workbench.holder = None


def test_files_that_arrive_together_wait_together(client, tasks, studio, home):  # noqa: F811
    calls = answers(tasks, *({"text": "x"} for _ in range(3)))
    uid = add(client, tasks, due=False, minutes=None, text="", watch={"folder": str(home / "In"), "types": ["text"]})
    studio.workbench.holder = Holder("bild", "clip")

    def look():
        tasks.inbox.looked.clear()
        tick(client, tasks)

    look()
    for number in (1, 2, 3):
        path = home / "In" / f"{number}.txt"
        path.write_text(f"Text {number}", encoding="utf-8")
        os.utime(path, (number, number))
    look()
    look()
    assert not calls and set(tasks.arrivals[uid]) == {"1.txt", "2.txt", "3.txt"}
    tasks.arrivals[uid] = {name: at - TURN_SECONDS for name, at in tasks.arrivals[uid].items()}
    for _ in range(3):  # one after the other, and none of them waits all over again
        look()
    assert [c[1] for c in calls] == ["Text 1", "Text 2", "Text 3"] and uid not in tasks.arrivals
    studio.workbench.holder = None


def test_a_repeat_does_not_wait_for_its_place_once_more(client, tasks, studio):  # noqa: F811
    calls = answers(tasks, {"text": "x"}, {"text": "y"})
    studio.workbench.holder = Holder("bild", "clip")
    uid = add(client, tasks)
    change(tasks, uid, next=time.time() - 1)
    tick(client, tasks)
    assert not calls  # a first run waits for its place
    change(tasks, uid, next=time.time() - 1, tries=1)
    tick(client, tasks)
    assert len(calls) == 1
    change(tasks, uid, next=time.time() + 999, manual=time.time() - 1, hand_tries=1)
    tick(client, tasks)
    assert len(calls) == 2
    studio.workbench.holder = None
