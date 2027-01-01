"""Image engine: read output, compute progress, check model files."""

import json
import os
import sys

import pytest

from studio_server import engine as engine_module
from studio_server.engine import (
    CUSTOM_MODELS,
    REQUIRED_MODELS,
    SQLITE_MAGIC,
    Engine,
    EngineProgress,
    LineSplitter,
    _error_message,
    build_argv,
    is_blank,
    is_degenerate,
    preset_config,
)

from conftest import POSIX, posix_only

REAL_OUTPUT = (
    b"Backend: local\n"
    b"Models directory: /x/modelle\n"
    b"\n"
    b"\x1b[1A\x1b[KStarting... [ ] 0  %\n"
    b"\x1b[1A\x1b[KProcessing... [ ] 3  %\n"
    b"\x1b[1A\x1b[KProcessing... [ ] 8  %\n"
    b"\x1b[1A\x1b[KSampling... 1 / 8 [ ] 3  %\n"
    b"\x1b[1A\x1b[KSampling... 2 / 8 [ ] 14 %\n"
    b"\x1b[1A\x1b[KSampling... 3 / 8 [ ] 25 %\n"
    b"\x1b[1A\x1b[KSampling... 8 / 8 [\xe2\x96\x88] 79 %\n"
    b"\x1b[1A\x1b[KFinishing... [\xe2\x96\x88] 90 %\n"
    b"\x1b[1A\x1b[KGenerated [\xe2\x96\x88] 100%\n"
    b"Wrote: /x/out.png\n"
    b"Generation timing:\n"
    b"  Total generation time (including model loading): 45.42 s\n"
    b"  Sampling step time (8 step(s)): avg 4.24 s, median 4.01 s\n"
)


def test_line_splitter_strips_ansi_and_survives_any_chunking():
    expected = LineSplitter().feed(REAL_OUTPUT)
    assert expected[2] == "Starting... [ ] 0  %"
    assert "Sampling... 8 / 8 [█] 79 %" in expected
    for size in (1, 2, 3, 5, 7, 64):
        splitter = LineSplitter()
        lines = []
        for i in range(0, len(REAL_OUTPUT), size):
            lines += splitter.feed(REAL_OUTPUT[i:i + size])
        lines += splitter.flush()
        assert lines == expected, size


def test_line_splitter_handles_carriage_returns_and_partial_tail():
    s = LineSplitter()
    assert s.feed(b"Sampling... 1 / 8\rSampling... 2 / 8\r\nSampl") == ["Sampling... 1 / 8", "Sampling... 2 / 8"]
    assert s.feed(b"ing... 3 / 8") == []
    assert s.flush() == ["Sampling... 3 / 8"]


def test_progress_follows_real_output():
    p = EngineProgress(steps=8, width=1216, height=896, started=0.0)
    t = 0.0
    seen = []
    for line in LineSplitter().feed(REAL_OUTPUT):
        t += 1.0
        p.update(line, t)
        seen.append((p.phase, p.step, p.progress()))
    assert ("laedt_modell", None, 0.0) in seen
    assert ("rechnet", 1, 0.0) in seen
    assert ("rechnet", 3, 0.25) in seen
    assert p.phase == "speichert" and p.step == 8 and p.progress() == 0.99
    assert p.wrote == "/x/out.png"
    assert p.total_seconds == pytest.approx(45.42)


def test_total_time_in_milliseconds():
    p = EngineProgress(steps=8, width=64, height=64, started=0.0)
    p.update("Total generation time (including model loading): 850 ms", 1.0)
    assert p.total_seconds == pytest.approx(0.85)


def test_remaining_uses_step_rate_after_two_steps():
    p = EngineProgress(steps=40, width=1216, height=896, started=0.0)
    p.update("Processing... [ ] 8  %", 1.0)
    # before rendering: from the learned duration
    assert p.remaining(now=5.0, expected_total=180.0) == pytest.approx(175.0)
    p.update("Sampling... 1 / 40", 6.0)
    p.update("Sampling... 2 / 40", 10.0)
    assert p.step_rate() is None  # only 1 step done
    p.update("Sampling... 3 / 40", 14.0)
    assert p.step_rate() == pytest.approx(4.0)
    # 38 steps open (3..40), 1 s in the current step, plus ~7 s decoding
    assert p.remaining(now=15.0, expected_total=0.0) == pytest.approx(38 * 4.0 - 1.0 + 7.0)
    # with a learned total duration (sustained performance): weighted at first, never below it
    rate_only = 38 * 4.0 - 1.0 + 7.0
    assert p.remaining(now=15.0, expected_total=300.0) == pytest.approx(
        rate_only + (1 - 2 / 40) * (300.0 - 15.0 - rate_only))
    assert p.remaining(now=15.0, expected_total=100.0) == pytest.approx(rate_only)
    p.update("Finishing... [ ] 90 %", 170.0)
    assert p.remaining(now=173.0, expected_total=999.0) == pytest.approx(4.0)
    assert p.remaining(now=190.0, expected_total=999.0) == 0.0


def test_preset_config_uses_enum_numbers():
    e = preset_config("entwurf")
    assert (e["steps"], e["shift"], e["resolutionDependentShift"]) == (8, 6.5, False)
    assert e["sampler"] == 16 and e["seedMode"] == 2 and e["guidanceScale"] == 1
    assert e["hiresFix"] is False and e["upscaler"] == "" and e["refinerModel"] == ""
    assert e["batchCount"] == 1 and e["batchSize"] == 1 and e["loras"] == []


def test_build_argv_always_offline(tmp_path):
    argv = build_argv(
        binary=tmp_path / "cli", models_dir=tmp_path / "m", preset="entwurf", width=1216, height=896,
        seed=2**32 - 1, prompt_file=tmp_path / "p.txt", negative_prompt_file=None, output=tmp_path / "o.png",
    )
    assert argv[1:5] == ["generate", "--local", "--offline", "--no-download-missing"]
    assert argv[argv.index("--seed") + 1] == str(2**32 - 1)
    assert argv[-2:] == ["-o", str(tmp_path / "o.png")]


def make_engine(tmp_path, sizes=None):
    models = tmp_path / "modelle"
    models.mkdir(exist_ok=True)
    binary = tmp_path / "cli"
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    for name in REQUIRED_MODELS:
        (models / name).write_bytes(SQLITE_MAGIC + b"\0" * 64)
    return Engine(binary=binary, models_dir=models, work_dir=tmp_path / "arbeit",
                  model_sizes=sizes or {}, cli_temp_dir=False, side_effect_dir=tmp_path / "se")


def test_check_ready_and_writes_custom_json(tmp_path):
    engine = make_engine(tmp_path)
    status = engine.check()
    assert status.as_dict() == {"ready": True, "detail": None, "models_missing": []}
    entries = json.loads((tmp_path / "modelle" / "custom.json").read_text())
    assert [e["file"] for e in entries] == [e["file"] for e in CUSTOM_MODELS]


def test_custom_json_is_merged_not_replaced(tmp_path):
    engine = make_engine(tmp_path)
    own = {"name": "Eigenes", "file": "eigen.ckpt"}
    (tmp_path / "modelle" / "custom.json").write_text(json.dumps([own]))
    assert engine.check().ready
    entries = json.loads((tmp_path / "modelle" / "custom.json").read_text())
    assert [e["file"] for e in entries] == ["eigen.ckpt", CUSTOM_MODELS[0]["file"]]


@posix_only  # chmod(0) does not make a file unreadable on Windows
def test_check_reports_incomplete_unreadable_and_invalid_files(tmp_path):
    engine = make_engine(tmp_path, sizes={"qwen_image_2.1_turbo_i8x.ckpt": 10_000})
    models = tmp_path / "modelle"
    (models / "qwen_image_2.1_vae_f16.ckpt").write_bytes(b"kaputt" * 10)
    te = models / "qwen_3_vl_8b_instruct_i8x.ckpt"
    te.chmod(0)
    try:
        status = engine.check()
    finally:
        te.chmod(0o644)
    assert status.ready is False
    assert status.models_missing == [
        "qwen_image_2.1_turbo_i8x.ckpt", "qwen_3_vl_8b_instruct_i8x.ckpt", "qwen_image_2.1_vae_f16.ckpt"]
    assert "unvollständig" in status.detail
    assert "Studio darf qwen_3_vl_8b_instruct_i8x.ckpt nicht lesen" in status.detail
    assert "keine gültige Modelldatei" in status.detail
    assert status.blocking("entwurf") is not None  # Turbo itself is broken, and it lacks the VAE and the text encoder too


def test_check_missing_binary_and_dir(tmp_path):
    engine = Engine(binary=tmp_path / "fehlt", models_dir=tmp_path / "auch-weg", work_dir=tmp_path / "a",
                    cli_temp_dir=False)
    status = engine.check()
    assert status.ready is False
    assert status.models_missing == REQUIRED_MODELS
    assert "Bild-Engine fehlt" in status.detail and "Modellordner fehlt" in status.detail
    assert "Bild-Engine fehlt" in status.blocking("entwurf")


def test_check_refuses_app_container(tmp_path):
    container = tmp_path / "Library" / "Containers" / "com.liuliu.draw-things" / "Models"
    container.mkdir(parents=True)
    engine = Engine(binary=tmp_path / "cli", models_dir=container, work_dir=tmp_path / "a", cli_temp_dir=False)
    status = engine.check()
    assert status.ready is False
    assert "gehört einer anderen App" in status.detail
    assert not (container / "custom.json").exists()


def test_degenerate_gray_noise_is_detected(tmp_path):
    from PIL import Image

    gray = tmp_path / "grau.png"
    Image.effect_noise((256, 256), 10).convert("RGBA").save(gray)
    white = tmp_path / "weiss.png"
    Image.new("RGB", (256, 256), (245, 245, 245)).save(white)
    real = tmp_path / "echt.png"
    Image.linear_gradient("L").convert("RGB").save(real)
    assert is_degenerate(gray) is True
    assert is_degenerate(white) is False
    assert is_degenerate(real) is False


def test_blank_images_of_any_brightness_are_detected(tmp_path):
    """Black from NaN, but also white and dark grey: is_degenerate does not catch them."""
    from PIL import Image, ImageDraw

    for name, color in (("schwarz", (0, 0, 0)), ("weiss", (255, 255, 255)), ("dunkel", (60, 60, 60))):
        path = tmp_path / f"{name}.png"
        Image.new("RGB", (1216, 896), color).save(path)
        assert is_degenerate(path) is False
        assert is_blank(path) is True, name
    # a real subject on a white background, fine noise, gradient: not an empty image
    motif = Image.new("RGB", (1216, 896), (250, 250, 250))
    ImageDraw.Draw(motif).ellipse((500, 350, 700, 550), fill=(30, 60, 140))
    motif.save(tmp_path / "motiv.png")
    Image.effect_noise((256, 256), 40).convert("RGB").save(tmp_path / "rauschen.png")
    Image.linear_gradient("L").convert("RGB").save(tmp_path / "verlauf.png")
    for name in ("motiv", "rauschen", "verlauf"):
        assert is_blank(tmp_path / f"{name}.png") is False, name


def test_error_messages():
    # 128+n exit codes are named the same on every OS (fixed table, not the signal module)
    assert "abgestürzt (SIGTRAP)" in _error_message(133, [])
    assert "abgestürzt (SIGSEGV)" in _error_message(139, [])
    if POSIX:  # a negative return code is a real POSIX signal (Windows has no SIGKILL)
        assert "abgestürzt (SIGKILL)" in _error_message(-9, [])
    assert "findet das Bildmodell nicht" in _error_message(64, ["Error: Could not resolve --model 'x'."])
    assert _error_message(1, ["Error: Image dimensions must be multiples of 64"]) == (
        "Bildgröße muss ein Vielfaches von 64 sein.")
    assert _error_message(1, []) == "Die Bild-Engine meldet einen Fehler (Code 1)."


def test_clean_work_dir_removes_only_runs(tmp_path):
    engine = make_engine(tmp_path)
    work = tmp_path / "arbeit"
    (work / "lauf-abc").mkdir(parents=True)
    (work / "lauf-abc" / "prompt.txt").write_text("geheim")
    (work / "anderes").mkdir()
    engine.clean_work_dir()
    assert sorted(os.listdir(work)) == ["anderes"]


def test_private_prompt_file_keeps_exact_bytes(tmp_path):
    """Prompt files reach the engine byte for byte (no CRLF translation on Windows)."""
    from studio_server.engine import _private_file

    text = "Zeile eins\nZeile zwei – Größe\n"
    path = _private_file(tmp_path / "prompt.txt", text)
    assert path.read_bytes() == text.encode("utf-8")


# ---- the folder of Draw Things outside the work folder ------------------------------------------
NAMES = [f"{i:08X}-1D2B-4C1E-9B7E-2A1B3C4D5E6F" for i in range(4)]


@pytest.fixture
def side(tmp_path, monkeypatch):
    """A stand-in for the temporary folder of the user, and who has which file open."""
    temp = tmp_path / "temp"
    temp.mkdir()
    users = {}
    monkeypatch.setattr(engine_module, "_opened_by", lambda files: {
        pid for f in files for pid in users.get(f.parent.name, ())})
    engine = Engine(binary=tmp_path / "cli", models_dir=tmp_path, work_dir=tmp_path / "work", cli_temp_dir=temp,
                    side_effect_dir=tmp_path / "se")
    engine.work_dir.mkdir()

    def folder(name, *pids, file="config.sqlite3"):
        (temp / name).mkdir()
        (temp / name / file).write_bytes(b"x")
        users[name] = pids

    return engine, temp, users, folder


@pytest.mark.anyio
async def test_the_next_start_removes_the_folder_of_a_killed_run(side):
    engine, temp, users, folder = side
    folder(NAMES[0], 7)           # there before, of another program
    state = engine._before_run()
    folder(NAMES[1], 8)           # the person's own draw-things-cli, started meanwhile
    folder(NAMES[2], 42)          # ours
    folder(NAMES[3])              # nobody says whose
    await engine._watch_side_files(42, state)
    users.clear()                 # the server and every program were killed
    engine.clean_work_dir()
    assert sorted(p.name for p in temp.iterdir()) == [NAMES[0], NAMES[1], NAMES[3]]
    assert not engine.side_files.exists()


def test_a_noted_folder_stays_if_it_is_in_use_or_holds_more(side):
    engine, temp, users, folder = side
    folder(NAMES[0], 9)
    folder(NAMES[1])
    (temp / NAMES[1] / "picture.png").write_bytes(b"x")
    folder("notes")
    for names in ([NAMES[0]], [NAMES[1]], ["notes"], ["../temp/notes"], "x", [1]):
        engine.side_files.write_text(json.dumps(names))
        engine.clean_work_dir()
    engine.side_files.write_text("{")
    engine.clean_work_dir()
    assert len(list(temp.iterdir())) == 3


@pytest.mark.skipif(sys.platform != "darwin", reason="Draw Things and lsof of macOS")
def test_lsof_names_the_program_that_has_the_file_open(tmp_path):
    file = tmp_path / "config.sqlite3"
    file.write_bytes(b"x")
    assert engine_module._opened_by([file]) == set()
    with file.open("rb"):
        assert engine_module._opened_by([file]) == {os.getpid()}
    assert engine_module._opened_by([tmp_path / "gone"]) is None
