"""Workbench: FIFO lock for the text and image models."""

import asyncio

import pytest

from studio_server.workbench import Holder, Workbench

pytestmark = pytest.mark.anyio


async def test_free_lock_is_taken_immediately():
    wb = Workbench()
    assert wb.state == "frei"
    async with wb.hold(Holder("text")):
        assert wb.state == "text"
    assert wb.state == "frei"


async def test_fifo_order():
    wb = Workbench()
    order: list[str] = []
    first = Holder("bild", label="Bild 1")
    await wb.acquire(first)

    async def worker(name: str, kind: str):
        async with wb.hold(Holder(kind, label=name)):
            order.append(name)
            await asyncio.sleep(0.01)

    tasks = []
    for name, kind in [("a", "text"), ("b", "bild"), ("c", "text")]:
        tasks.append(asyncio.create_task(worker(name, kind)))
        await asyncio.sleep(0)  # fix the order of queuing
    await asyncio.sleep(0.01)
    assert order == []
    assert wb.waiting == 3
    wb.release()
    await asyncio.gather(*tasks)
    assert order == ["a", "b", "c"]
    assert wb.state == "frei"


async def test_waiter_gets_reason_and_estimate():
    wb = Workbench()
    running = Holder("bild", label="Bildauftrag B-0007 läuft", remaining=lambda: 42.4)
    await wb.acquire(running)
    infos = []
    task = asyncio.create_task(wb.acquire(Holder("text"), on_wait=infos.append))
    await asyncio.sleep(0.01)
    assert infos == [{"holder": "bild", "reason": "Bildauftrag B-0007 läuft", "seconds": 42, "position": 0}]
    wb.release()
    await task
    assert wb.state == "text"


async def test_estimate_adds_queued_image_jobs():
    wb = Workbench()
    await wb.acquire(Holder("bild", remaining=lambda: 10))
    t1 = asyncio.create_task(wb.acquire(Holder("bild", estimate=45)))
    await asyncio.sleep(0)
    infos = []
    t2 = asyncio.create_task(wb.acquire(Holder("text"), on_wait=infos.append))
    await asyncio.sleep(0.01)
    assert infos[0]["seconds"] == 55
    assert infos[0]["position"] == 1
    wb.release()
    await t1
    wb.release()
    await t2


async def test_cancelled_waiter_is_skipped():
    wb = Workbench()
    await wb.acquire(Holder("bild"))
    cancelled = asyncio.create_task(wb.acquire(Holder("text", label="weg")))
    await asyncio.sleep(0)
    later = asyncio.create_task(wb.acquire(Holder("text", label="später")))
    await asyncio.sleep(0)
    cancelled.cancel()
    await asyncio.sleep(0)
    wb.release()
    await later
    assert wb.holder.label == "später"
    wb.release()
    assert wb.state == "frei"


async def test_while_a_schedule_has_its_turn_pictures_stay_in_their_queue():
    wb = Workbench()
    wb.turn = True
    assert not wb.try_acquire(Holder("bild"))
    assert wb.try_acquire(Holder("text"))  # an answer may come between two steps
    wb.release()
    wb.turn = False
    assert wb.try_acquire(Holder("bild"))
