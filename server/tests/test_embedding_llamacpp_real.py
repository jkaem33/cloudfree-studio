"""Integration test: knowledge embeddings with the real llama.cpp `llama-server` and a GGUF model.

Skipped unless both are given (CI job "Knowledge embeddings (Linux, real llama-server)" in
.github/workflows/ci.yml installs the catalog's llama.cpp CPU build and the catalog entry
`qwen3-embedding-0.6b-gguf` through `studio_server.model_setup`, both sha256-checked):

    STUDIO_TEST_LLAMA_SERVER=/path/to/llama-server
    STUDIO_TEST_EMBED_GGUF=/path/to/Qwen3-Embedding-0.6B-Q8_0.gguf

Nothing is downloaded here. Runs on the CPU (`-ngl 0`). With another embedding model
(`STUDIO_TEST_EMBED_POOLING=cls` for BERT models such as bge-small) the dimension checks
follow the model instead of 1024.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from studio_server import platform_support
from studio_server.embedding_llamacpp import LlamaCppEmbedder
from studio_server.embedding_llamacpp import MAX_LENGTH
from studio_server.knowledge import EMBED_GGUF_NAME, gguf_model_name

SERVER = os.environ.get("STUDIO_TEST_LLAMA_SERVER")
GGUF = os.environ.get("STUDIO_TEST_EMBED_GGUF")
# "last" (Qwen3-Embedding, the default), "cls"/"mean" for other models, "model" = the GGUF's own setting
POOLING = os.environ.get("STUDIO_TEST_EMBED_POOLING", "last").strip().lower() or "last"

pytestmark = pytest.mark.skipif(
    not (SERVER and GGUF and Path(SERVER).is_file() and Path(GGUF).is_file()),
    reason="real llama.cpp embedding test: set STUDIO_TEST_LLAMA_SERVER and STUDIO_TEST_EMBED_GGUF",
)

QWEN = bool(GGUF) and Path(GGUF or "").name.lower().startswith("qwen3-embedding")

PASSAGES = [
    "Die Kaltmiete für die Wohnung beträgt 840 Euro im Monat, die Nebenkosten kommen extra dazu.",
    "Für den Apfelkuchen brauchst du sechs Äpfel, eine Prise Zimt und 200 Gramm Zucker.",
    "Der Zug nach Hamburg fährt morgen um 7:15 Uhr von Gleis 4 ab.",
]
QUESTIONS = [
    ("Wie hoch ist die Miete im Monat?", 0),
    ("Welche Zutaten brauche ich für den Kuchen?", 1),
    ("Wann fährt der Zug ab?", 2),
]


def make(tmp_path: Path) -> LlamaCppEmbedder:
    model = Path(GGUF or "")
    return LlamaCppEmbedder(
        model, server_bin=Path(SERVER or ""), run_dir=tmp_path / "work", gpu_layers=0, start_timeout=180,
        model_name=gguf_model_name(model), pooling=None if POOLING == "model" else POOLING,
    )


@pytest.fixture
def embedder(tmp_path):
    e = make(tmp_path)
    yield e
    e.close()


def test_real_vectors_rank_the_right_passage(embedder):
    docs = embedder.embed(PASSAGES)
    assert docs.dtype == np.float32 and docs.ndim == 2 and docs.shape[0] == len(PASSAGES)
    if QWEN:
        assert docs.shape[1] == 1024 and embedder.model_name == EMBED_GGUF_NAME
    assert np.allclose(np.linalg.norm(docs, axis=1), 1.0, atol=1e-4)
    print("props:", {k: embedder.props.get(k) for k in ("model_path", "bos_token", "eos_token", "build_info")})
    print("special tokens: prefix", embedder._prefix, "suffix", embedder._suffix)
    if QWEN:
        # Qwen3-Embedding reads the last token: it must be the end token (one, not two)
        assert len(embedder._suffix) == 1
    for question, want in QUESTIONS:
        q = embedder.embed([question], query=True)[0]
        scores = docs @ q
        print(f"{question!r}: {np.round(scores, 3).tolist()}")
        assert int(np.argmax(scores)) == want, (question, scores)
    # the same text gives the same vector; a batch gives the same vectors as single requests
    again = embedder.embed([PASSAGES[0]])[0]
    assert float(again @ docs[0]) > 0.999
    batch = embedder.embed([f"Satz {i}: {PASSAGES[i % 3]}" for i in range(20)])
    single = embedder.embed(["Satz 7: " + PASSAGES[1]])[0]
    assert batch.shape[0] == 20 and float(batch[7] @ single) > 0.999


def test_real_long_text_is_cut_not_refused(embedder):
    words = " ".join(f"Wort{i}" for i in range(6000))
    v = embedder.embed([words, "kurz"])
    assert v.shape[0] == 2 and np.all(np.isfinite(v))
    tokens = embedder._tokens_for(words)
    assert len(tokens) == MAX_LENGTH


def test_real_unload_stops_the_process(embedder):
    embedder.load()
    pid = embedder.pids()[0]
    embedder.unload()
    assert not embedder.loaded and embedder.pids() == []
    assert platform_support.terminate_tree(pid, 0.1) is True  # already gone


def test_real_index_and_search(make_app, tmp_path, monkeypatch):
    """Studio's knowledge index end to end: share a folder, index it, ask a German question."""
    if not QWEN:
        import studio_server.knowledge as knowledge

        monkeypatch.setattr(knowledge, "MIN_SCORE", 0.0)  # MIN_SCORE was measured for Qwen3-Embedding
    home = tmp_path / "benutzer"
    docs = home / "Dokumente"
    docs.mkdir(parents=True)
    (docs / "mietvertrag.md").write_text("# Mietvertrag\n\n" + PASSAGES[0] + "\n", encoding="utf-8")
    (docs / "rezept.txt").write_text(PASSAGES[1] + "\n", encoding="utf-8")
    (docs / "reise.txt").write_text(PASSAGES[2] + "\n", encoding="utf-8")
    embedder = make(tmp_path)
    app = make_app(start_workers=False, embed_backend=embedder, wissen_root=home)
    studio = app.state.studio
    try:
        with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
            assert c.post("/api/wissen/ordner", json={"pfad": str(docs)}).status_code == 201

            async def index():
                studio.idle_gate.idle_after = 0.0
                studio.idle_gate.touch()
                for _ in range(30):
                    await studio.wissen.step()
                    if studio.wissen.state == "fertig":
                        return
                raise AssertionError(studio.wissen.state)

            asyncio.run(index())
            entries = studio.wissen.index.snapshot().values()
            assert len(entries) == 3 and {e["model"] for e in entries} == {embedder.model_name}
            hits = asyncio.run(studio.wissen.search("Wie hoch ist die Miete im Monat?"))
            print("hits:", [(h["name"], h["score"]) for h in hits])
            assert hits and hits[0]["name"] == "mietvertrag.md"
            probe = c.post("/api/wissen/suche", json={"frage": "Welche Zutaten brauche ich für den Kuchen?"})
            assert probe.status_code == 200 and probe.json()["treffer"][0]["name"] == "rezept.txt"
    finally:
        studio.einbettung.shutdown()
        embedder.close()
