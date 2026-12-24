"""Every render path refuses a model that is not verified, or whose licence nobody accepted.

The guards stand in front of the engines and workers: without them a request would reach files that Studio
did not check. The licence has no second check behind it.
"""
import asyncio
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from studio_server import engine, guided

CANNY, DEPTH, FLUX = "sd15-controlnet-canny", "sd15-controlnet-depth", "flux2-klein-4b-mlx"


def reached(*_):
    raise AssertionError("the guard let the model through")


@pytest.fixture(params=["entry_verified", "license_accepted"])
def refuse(request, client, monkeypatch):
    """`refuse(id)`: this one model fails one of the two conditions, every other model meets both."""
    manager = client.app.state.studio.models

    def set_up(model):
        for target, name in ((manager, "entry_verified"), (manager.state, "license_accepted")):
            monkeypatch.setattr(target, name, lambda e, name=name: name != request.param or e.id != model)
        return client.app.state.studio
    return set_up


@pytest.mark.parametrize("model,guide,refused", [(FLUX, None, FLUX), (CANNY, None, CANNY), (CANNY, DEPTH, DEPTH)])
def test_guided_pictures(refuse, tmp_path, monkeypatch, model, guide, refused):
    studio = refuse(refused)
    assert studio.models.cat.get(refused) and isinstance(studio.engine, engine.DrawThingsEngine)
    guides = [SimpleNamespace(model=guide, weight=.5)] if guide else []
    body = SimpleNamespace(model=model, kind="image", pixels=512, guides=guides, prepared=False, audio_guide=False, pcm_bytes=0)

    monkeypatch.setattr(guided, "gate", reached)
    with pytest.raises(HTTPException) as refusal:
        asyncio.run(guided.run(studio, body, tmp_path, None, guided.nothing))
    assert refusal.value.status_code == 409


def test_voices(refuse, client, monkeypatch):
    studio = client.app.state.studio
    voice = next(e.id for e in studio.models.cat.entries if e.role == "tts" and e.backend == "sherpa" and not e.retired)
    refuse(voice)
    monkeypatch.setattr(studio.betrieb, "memory_gate", reached)
    answer = client.post("/api/workspace/audio/tts", json={"voice": voice, "text": "Test"})
    assert answer.status_code == 409
