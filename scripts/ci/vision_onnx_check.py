#!/usr/bin/env python3
"""Tries the Windows and Linux image analysis with the real models: text, cut-out, pose, depth, faces.

    cd server && uv run python ../scripts/ci/vision_onnx_check.py <models folder> [--faces-picture FILE] [--pose-picture FILE]

<models folder> is Studio's `models/`, with the packages installed through setup or the app. The script
downloads nothing. It draws its own pictures (a text with umlauts, a shape on a plain ground), gives them
to `onnx_vision_worker.py` as Studio does, and prints PASS, FAIL or SKIP for each function. No drawing
replaces a photo of a person: without the two pictures it checks only that pose and faces answer and find
nobody in a plain picture. Exit code 1 if anything failed or nothing could be checked.
"""
import argparse
import io
import json
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "server/src/studio_server"
LINES = ["Grüße aus Köln", "Äpfel, Öl und Übermut", "Straße 27, 50667"]
FONTS = ("DejaVuSans.ttf", "LiberationSans-Regular.ttf", "arial.ttf", "segoeui.ttf", "Arial.ttf")
LIMIT = 600


def models():
    sys.path.insert(0, str(ROOT / "server/src"))
    from studio_server import catalog, onnx_vision

    cat = catalog.load()
    return {kind: cat.get(name) for kind, name in onnx_vision.MODELS.items()}


def png(image):
    output = io.BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def ask(folder, kind, entry, requests):
    """The answers of one worker process to (action, data), as Studio gets them."""
    argv = [sys.executable, "-IB", str(SOURCE / "worker_host.py"), str(SOURCE / "onnx_vision_worker.py"), kind]
    for part in entry.files:
        argv += [str(folder / entry.path / part.path), part.sha256]
    sent = b""
    for action, data in requests:
        sent += (struct.pack("<I", len(data)) if kind == "faces"
                 else json.dumps({"action": action, "size": len(data)}).encode() + b"\n") + data
    done = subprocess.run(argv, input=sent, capture_output=True, timeout=LIMIT)
    if done.returncode:
        raise RuntimeError(f"worker ended with {done.returncode}: {done.stderr.decode('utf-8', 'replace')[-600:]}")
    stream = io.BytesIO(done.stdout)
    answers = []
    for _ in requests:
        while "page" in (header := json.loads(stream.readline())):
            pass  # how far it is in a PDF
        answers.append(header if kind == "faces" else (header, stream.read(header.get("size", 0))))
    if any(isinstance(a, tuple) and a[0].get("error") == "failed" for a in answers):
        raise RuntimeError(done.stderr.decode("utf-8", "replace")[-600:])
    return answers


def written(size=44):
    """A page with LINES, in a font that has umlauts."""
    for name in FONTS:
        try:
            font = ImageFont.truetype(name, size)
            break
        except OSError:
            continue
    else:
        font = ImageFont.load_default(size)
    page = Image.new("RGB", (900, 420), "white")
    pen = ImageDraw.Draw(page)
    for i, line in enumerate(LINES):
        pen.text((60, 50 + 110 * i), line, fill="black", font=font)
    return page


def shape():
    """A red ball with a shadow on a gray ground, and where it is."""
    image = Image.new("RGB", (800, 600), (198, 202, 206))
    pen = ImageDraw.Draw(image)
    pen.ellipse((270, 440, 560, 490), fill=(150, 153, 156))
    for i in range(120):
        pen.ellipse((280 + i * .6, 180 + i * .5, 540 - i, 460 - i), fill=(150 + i * 2 // 3, 20 + i, 24 + i))
    mask = Image.new("L", image.size)
    ImageDraw.Draw(mask).ellipse((280, 180, 540, 460), fill=255)
    return image, np.asarray(mask) > 0


def check_ocr(run, _):
    requests = [("ocr", png(written()))]
    scan = io.BytesIO()
    written().save(scan, "PDF", resolution=110)
    try:
        import pypdfium2  # noqa: F401
        requests.append(("ocr", scan.getvalue()))
    except ImportError:
        print("     scanned PDF not checked: pypdfium2 is not installed")
    for number, (header, text) in enumerate(run(requests)):
        text = text.decode("utf-8")
        wanted = "\n".join(LINES) if not number else "[1]\n" + "\n".join(LINES)
        if text != wanted:
            raise AssertionError(f"{'PDF' if number else 'picture'}: read {text!r}, expected {wanted!r} ({header})")
    return f"{len(requests)} file(s) read without a mistake"


def check_cutout(run, _):
    image, inside = shape()
    (header, whole), (_, first) = run([("foreground", png(image)), ("subject1", png(image))])
    if "error" in header:
        raise AssertionError("no subject found")
    scores = []
    for data in (whole, first):
        with Image.open(io.BytesIO(data)) as result:
            found = np.asarray(result.getchannel("A")) > 127
        scores.append((found & inside).sum() / max(1, (found | inside).sum()))
    if min(scores) < .85:
        raise AssertionError(f"overlap with the drawn shape only {scores[0]:.2f} and {scores[1]:.2f}")
    return f"overlap with the drawn shape {scores[0]:.2f}"


def check_pose(run, picture):
    empty = png(Image.new("RGB", (640, 480), (120, 140, 160)))
    requests = [("pose", empty)] + ([("pose", picture.read_bytes())] if picture else [])
    answers = run(requests)
    if answers[0][0] != {"error": "subject"}:
        raise AssertionError("found a person in a plain picture")
    if not picture:
        return "nobody found in a plain picture; a real person was NOT checked (--pose-picture)"
    header, data = answers[1]
    if "error" in header:
        raise AssertionError(f"no person found in {picture.name}")
    with Image.open(io.BytesIO(data)) as drawing:
        share = np.asarray(drawing).any(axis=2).mean()
    if not .0005 < share < .3:
        raise AssertionError(f"the drawing covers {share:.1%}")
    return f"pose drawn, covers {share:.1%}; compare it with the picture yourself"


def check_depth(run, _):
    image, inside = shape()
    (header, data), = run([("depth", png(image))])
    if "error" in header:
        raise AssertionError(header)
    with Image.open(io.BytesIO(data)) as result:
        near = np.asarray(result.convert("L"), float)
    if near.shape != inside.shape or near.max() - near.min() < 200:
        raise AssertionError("no usable range")
    ball, wall = near[inside].mean(), near[:120].mean()
    if ball <= wall + 20:
        raise AssertionError(f"the ball ({ball:.0f}) is not nearer than the wall ({wall:.0f})")
    return f"ball {ball:.0f}, wall {wall:.0f} (near is white)"


def check_faces(run, picture):
    empty = png(Image.new("RGB", (640, 480), (120, 140, 160)))
    answers = run([("", empty)] + ([("", picture.read_bytes())] if picture else []))
    if answers[0]:
        raise AssertionError("found a face in a plain picture")
    if not picture:
        return "no face found in a plain picture; a real face was NOT checked (--faces-picture)"
    if not answers[1]:
        raise AssertionError(f"no face found in {picture.name}")
    return f"faces (x, y, width, height): {[[round(v, 3) for v in box] for box in answers[1]]}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("models", type=Path)
    parser.add_argument("--faces-picture", type=Path, help="JPEG or PNG under 4 MB with a face")
    parser.add_argument("--pose-picture", type=Path, help="JPEG or PNG with a whole person")
    options = parser.parse_args()
    checks = {"ocr": (check_ocr, None), "cutout": (check_cutout, None), "pose": (check_pose, options.pose_picture),
              "depth": (check_depth, None), "faces": (check_faces, options.faces_picture)}
    counts = {"PASS": 0, "FAIL": 0, "SKIP": 0}
    for kind, entry in models().items():
        check, picture = checks[kind]
        began = time.monotonic()
        if not all((options.models / entry.path / part.path).is_file() for part in entry.files):
            word, text = "SKIP", "not installed"
        else:
            try:
                word, text = "PASS", check(lambda requests, k=kind, e=entry: ask(options.models, k, e, requests), picture)
            except (AssertionError, RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
                word, text = "FAIL", f"{type(exc).__name__}: {exc}"
        counts[word] += 1
        print(f"{word} {kind} ({entry.id}): {text} [{time.monotonic() - began:.1f} s]", flush=True)
    print(", ".join(f"{n} {word}" for word, n in counts.items()))
    return 1 if counts["FAIL"] or not counts["PASS"] else 0


if __name__ == "__main__":
    sys.exit(main())
