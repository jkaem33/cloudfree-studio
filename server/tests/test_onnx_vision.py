"""Text, cut-outs, poses, depth and faces on Windows and Linux: fake models and generated pictures, no weights."""
import hashlib
import io
import json
import math
import struct
import subprocess
import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import HTTPException
from PIL import Image, ImageDraw
from pypdf import PdfWriter

from studio_server import (catalog, compatibility, documents, enterprise, i18n, lipsync, native_media, onnx_vision,
                           platform_support, workflows)
from conftest import process_gone
from studio_server import onnx_vision_worker as worker
from studio_server.workbench import Holder

PC = {"linux-x64", "windows-x64", "linux-arm64", "windows-arm64"}


class Session:
    """What ONNX Runtime offers of a model: names, shape and `run`."""

    def __init__(self, answer, shape=(1, 3, None, None), kind="tensor(float)", outputs=("out",)):
        self.answer, self.shape, self.kind, self.outputs = answer, list(shape), kind, outputs
        self.seen = []

    def get_inputs(self):
        return [SimpleNamespace(name="pixels", type=self.kind, shape=self.shape)]

    def get_outputs(self):
        return [SimpleNamespace(name=name) for name in self.outputs]

    def run(self, names, feed):
        assert names is None
        (name, value), = feed.items()
        assert name == "pixels" and value.flags["C_CONTIGUOUS"]
        self.seen.append(value)
        return self.answer(value)


def model(answer, **options):
    session = Session(answer, **options)
    return worker.Model(session), session.seen


def picture(size=(320, 240), color="blue", kind="PNG"):
    output = io.BytesIO()
    Image.new("RGB", size, color).save(output, kind)
    return output.getvalue()


# ---- numbers for the models ----------------------------------------------------------------------
def test_pictures_become_normalized_tensors():
    value = worker.tensor(Image.new("RGB", (4, 2), (255, 0, 128)))
    assert value.shape == (1, 3, 2, 4) and value.dtype == np.float32
    expected = [(1 - .485) / .229, -.456 / .224, (128 / 255 - .406) / .225]
    assert np.allclose(value[0, :, 1, 3], expected, atol=1e-6)


def test_model_types_and_broken_results():
    half, seen = model(lambda x: [x.astype(np.float16)], kind="tensor(float16)")
    assert half(np.ones((1, 3, 2, 2), np.float32))["out"].dtype == np.float32
    assert seen[0].dtype == np.float16
    broken, _ = model(lambda x: [np.array([np.nan])])
    with pytest.raises(ValueError):
        broken(np.zeros((1, 3, 2, 2)))
    assert half.edges(7, 9) == (7, 9)
    fixed, _ = model(None, shape=(1, 3, 640, "width"))
    assert fixed.edges(7, 9) == (640, 9)


def test_parts_of_a_mask_touch_at_corners_too():
    mask = np.array([[1, 0, 0, 1, 1],
                     [0, 1, 0, 0, 0],
                     [0, 0, 0, 0, 1],
                     [1, 1, 1, 0, 1]], bool)
    found = worker.parts(mask)
    assert sorted(int((ends - starts).sum()) for _, starts, ends in found) == [2, 2, 2, 3]
    assert worker.parts(np.zeros((3, 3), bool)) == []
    # Two arms that meet only at the bottom are one part
    arms = np.array([[1, 0, 1], [1, 0, 1], [1, 1, 1]], bool)
    assert len(worker.parts(arms)) == 1
    assert (worker.fill(worker.parts(arms)[0], arms.shape) == arms).all()


# ---- text ---------------------------------------------------------------------------------------
YML = """Global:
  model_name: x
PostProcess:
  name: CTCLabelDecode
  character_dict:
  - G
  - r
  - ü
  - ß
  - e
  - Ä
  - Ö
  - ''''
  - '1'
  - "\\""
""".encode()


def chances(text, alphabet, blanks=True):
    """What a recognizer would answer for `text`: every sign twice, blanks between them."""
    steps = []
    for sign in text:
        steps += [alphabet.index(sign) + 1] * 2 + [0]
    result = np.full((1, len(steps), len(alphabet) + 1), .01, np.float32)
    result[0, range(len(steps)), steps] = .9
    return result


def test_character_list_and_ctc_with_umlauts():
    alphabet = worker.characters(YML)
    assert alphabet == ["G", "r", "ü", "ß", "e", "Ä", "Ö", "'", "1", '"']
    signs = [*alphabet, " "]
    text, sure = worker.spell(chances("Grüße Ä Ö1", signs)[0], alphabet)
    assert text == "Grüße Ä Ö1" and abs(sure - .9) < 1e-6
    # A double letter needs a blank in between; without one it is a single letter
    steps = np.eye(len(alphabet) + 1)[[1, 1, 0, 1, 2, 2]]
    assert worker.spell(steps, alphabet)[0] == "GGr"
    assert worker.spell(np.eye(len(alphabet) + 1)[[0, 0]], alphabet) == ("", 0.)
    with pytest.raises(ValueError):
        worker.spell(np.zeros((3, 5)), alphabet)
    with pytest.raises(ValueError):
        worker.characters(b"PostProcess:\n  name: x\n")


def test_text_boxes_grow_back_to_the_whole_line():
    chance = np.zeros((320, 640), np.float32)
    chance[100:120, 80:320] = .9
    chance[200:202, 80:320] = .9    # too thin
    chance[250:270, 80:320] = .3    # too unsure
    box, = worker.text_boxes(chance, (1280, 640))
    grow = 239 * 19 * 1.4 / (239 + 19) / 2
    left, right, top, bottom = 80 - grow, 319 + grow, 100 - grow, 119 + grow
    assert np.allclose(box, np.round(np.array([[left, top], [right, top], [right, bottom], [left, bottom]]) * 2))
    # A slanted line keeps its angle, and nothing leaves the picture
    canvas = Image.new("F", (640, 320))
    ImageDraw.Draw(canvas).line((100, 60, 400, 220), fill=.9, width=24)
    box, = worker.text_boxes(np.asarray(canvas), (640, 320))
    along = box[1] - box[0]
    assert abs(np.degrees(np.arctan2(along[1], along[0])) - np.degrees(np.arctan2(160, 300))) < 2
    chance[:] = 0
    chance[0:20, 0:300] = .9
    box, = worker.text_boxes(chance, (640, 320))
    assert box.min() == 0


def test_reading_order_and_turned_lines():
    def box(x, y, w=100, h=20):
        return np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], float)
    assert worker.in_lines([box(300, 14), box(10, 100), box(10, 10), box(10, 40)]) == [[2, 0], [3], [1]]
    image = Image.new("RGB", (200, 200), "white")
    image.paste("red", (50, 40, 150, 50))
    image.paste("blue", (50, 50, 150, 60))
    line = worker.straighten(image, box(50, 40))
    assert line.size == (100, 20) and line.getpixel((50, 4)) == (255, 0, 0) and line.getpixel((50, 15)) == (0, 0, 255)
    tall = worker.straighten(image, box(100, 20, 20, 100))
    assert tall.size == (100, 20)
    assert worker.straighten(image, box(5, 5, 1, 20)) is None


def test_line_tensor_is_blue_first_and_padded():
    line = worker.line_tensor(Image.new("RGB", (100, 24), (255, 0, 0)))
    assert line.shape == (1, 3, 48, 320)
    assert np.allclose(line[0, :, 20, 100], [-1, -1, 1]) and (line[0, :, :, 200:] == 0).all()
    assert worker.line_tensor(Image.new("RGB", (9000, 24))).shape[3] == 3200


def reader(texts):
    alphabet = worker.characters(YML)
    signs = [*alphabet, " "]
    answers = iter(texts)

    def detect(x):
        result = np.zeros((1, 1, *x.shape[2:]), np.float32)
        result[0, 0, 32:52, 64:260] = .9
        result[0, 0, 96:116, 64:260] = .9
        return [result]
    find, seen = model(detect)
    read, _ = model(lambda _: [chances(next(answers), signs)])
    return (find, read, alphabet), seen


def test_recognition_puts_lines_together():
    files, seen = reader(["Grüße", "Ä Ö"])
    text = worker.answer("ocr", "ocr", picture((400, 200), (255, 0, 0)), files).decode()
    assert text == "Grüße\nÄ Ö"
    assert seen[0].shape == (1, 3, 192, 384)
    # Blue first, but with the numbers in the order PP-OCR uses them
    assert np.allclose(seen[0][0, :, 0, 0], [-.485 / .229, -.456 / .224, (1 - .406) / .225], atol=1e-6)
    assert worker.text_canvas((8000, 4000)) == (2048, 1024) and worker.text_canvas((30, 20)) == (96, 64)


def test_pdf_pages_with_text_are_not_rendered(monkeypatch):
    closed = []

    class Page:
        def __init__(self, text, size):
            self.text, self.size = text, size

        def get_textpage(self):
            return SimpleNamespace(get_text_bounded=lambda: self.text)

        def get_size(self):
            return self.size

        def close(self):
            closed.append(self)

        def render(self, scale):
            size = tuple(math.ceil(v * scale) for v in self.size)
            assert max(size) <= worker.PDF_SIDE
            return SimpleNamespace(to_pil=lambda: Image.new("L", size))

    class Document(list):
        def close(self):
            self.clear()
    pages = [Page("An own text\r\nof this page", (595, 842)), Page(" 2 ", (595, 842)), Page("", (90000, 20))]
    fake = SimpleNamespace(PdfDocument=lambda data: Document(pages), PdfiumError=RuntimeError)
    monkeypatch.setitem(sys.modules, "pypdfium2", fake)
    looked = []

    def look(image):
        looked.append((image.mode, image.size))
        return "read" if len(looked) == 1 else ""
    told = []
    assert worker.pdf_text(b"%PDF", look, told.append) == "[1]\nAn own text\nof this page\n\n[2]\nread"
    assert told == [1, 2, 3]
    assert looked == [("RGB", (1555, 2200)), ("RGB", (2200, 1))] and closed == pages
    pages *= 9
    with pytest.raises(worker.Unreadable):
        worker.pdf_text(b"%PDF", look)

    def refuse(data):
        raise RuntimeError
    fake.PdfDocument = refuse
    with pytest.raises(worker.Unreadable):
        worker.pdf_text(b"%PDF", look)


def test_a_scanned_page_is_rendered_by_pdfium():
    pytest.importorskip("pypdfium2", reason="pypdfium2 is installed on Windows and Linux only")
    scan = Image.new("RGB", (595, 842), "white")
    scan.paste("black", (100, 100, 300, 200))
    data = io.BytesIO()
    scan.save(data, "PDF", resolution=72)
    seen = []

    def look(image):
        seen.append(image)
        return "read"
    assert worker.pdf_text(data.getvalue(), look) == "[1]\nread"
    image, = seen
    assert max(image.size) <= 2200 and max(image.size) >= 2199 and image.mode == "RGB"
    x, y = (round(v * 2200 / 842) for v in (200, 150))
    assert max(image.getpixel((x, y))) < 40 and min(image.getpixel((20, 20))) > 220
    with pytest.raises(worker.Unreadable):
        worker.pdf_text(b"%PDF-1.4 damaged", look)


# ---- cut-out --------------------------------------------------------------------------------------
def cutter(*areas):
    def answer(x):
        assert x.shape == (1, 3, 1024, 1024)
        logits = np.full((1, 1, 1024, 1024), -40, np.float32)
        for y1, y2, x1, x2 in areas:
            logits[0, 0, y1:y2, x1:x2] = 40
        return [logits]
    return model(answer)[0]


def alpha(data):
    with Image.open(io.BytesIO(data)) as image:
        assert image.mode == "RGBA" and image.size == (512, 256)
        assert image.getpixel((300, 100))[:3] == (0, 0, 255)
        return np.asarray(image.getchannel("A"))


def test_cut_out_whole_and_in_parts():
    cut = cutter((100, 300, 100, 200), (400, 900, 500, 900), (10, 20, 10, 20))
    source = picture((512, 256))
    whole = alpha(worker.answer("cutout", "foreground", source, [cut]))
    assert whole[150, 350] == 255 and whole[50, 75] == 255 and whole[5, 300] == 0
    first = alpha(worker.answer("cutout", "subject1", source, [cut]))
    assert first[150, 350] == 255 and first[50, 75] == 0      # the largest part comes first
    second = alpha(worker.answer("cutout", "subject2", source, [cut]))
    assert second[150, 350] == 0 and second[50, 75] == 255
    # The third is only a speck
    with pytest.raises(worker.NoSubject):
        worker.answer("cutout", "subject3", source, [cut])
    with pytest.raises(worker.NoSubject):
        worker.answer("cutout", "foreground", source, [cutter()])
    many = cutter(*[(100 * i, 100 * i + 40 + i, 0, 200) for i in range(10)])
    assert len(worker.subjects(worker.subject_mask(Image.new("RGB", (50, 50)), many))) == 8


def test_a_cut_out_keeps_what_was_transparent():
    source = Image.new("RGBA", (512, 256), (0, 0, 255, 255))
    source.paste((0, 0, 0, 0), (0, 0, 256, 256))
    result = worker.cut_out(source, cutter((0, 1024, 0, 1024)))
    assert result.getpixel((100, 100))[3] == 0 and result.getpixel((400, 100)) == (0, 0, 255, 255)


# ---- pose -----------------------------------------------------------------------------------------
def person_finder(*boxes):
    """YOLOX's answer for boxes (center, size, chance) in the 640 x 640 picture: one cell of the coarsest grid each."""
    def answer(x):
        assert x.shape == (1, 3, 640, 640)
        raw = np.zeros((1, 80**2 + 40**2 + 20**2, 85), np.float32)
        for n, (cx, cy, w, h, sure) in enumerate(boxes):
            column, row = int(cx // 32), int(cy // 32)
            cell = 80**2 + 40**2 + row * 20 + (column + n) % 20
            raw[0, cell, :6] = [cx / 32 - (column + n) % 20, cy / 32 - row, np.log(w / 32), np.log(h / 32), sure, 1]
        raw[0, 5, 4:7] = [1, 0, 1]   # a dog
        return [raw]
    return model(answer, shape=(1, 3, 640, 640))


def pose_reader(spots, sure=.9):
    """RTMPose's answer: point k at `spots[k]` of the 288 x 384 crop."""
    def answer(x):
        assert x.shape == (1, 3, 384, 288)
        across, down = np.zeros((1, 133, 576), np.float32), np.zeros((1, 133, 768), np.float32)
        for k, (px, py) in spots.items():
            across[0, k, round(px * 2)] = down[0, k, round(py * 2)] = sure
        return [across, down]
    return model(answer, shape=(1, 3, 384, 288), outputs=("simcc_x", "simcc_y"))


def test_people_are_found_where_they_are():
    find, seen = person_finder((160, 160, 100, 200, .9), (162, 160, 100, 200, .8), (400, 200, 60, 120, .7), (500, 200, 60, 90, .2))
    boxes = worker.people(Image.new("RGB", (1280, 960), (255, 0, 0)), find)
    # The picture is halved for the search; the double and the unsure one are gone
    assert np.allclose(boxes, [[220, 120, 420, 520], [740, 280, 860, 520]], atol=.01)
    assert seen[0][0, :, 100, 100].tolist() == [0, 0, 255] and seen[0][0, :, 600, 100].tolist() == [114] * 3


def test_joints_return_to_the_picture():
    spots = {k: (10 + 15 * k, 20 + 20 * k) for k in range(17)}
    estimate, seen = pose_reader(spots)
    box = np.array([100., 50, 200, 350])
    found = worker.joints(Image.new("RGB", (400, 400), (255, 0, 0)), box, estimate)
    # Padded by a quarter and widened to 3:4 around the center
    h = 300 * 1.25
    scale, left, top = h / 384, 150 - h * 288 / 384 / 2, 200 - h / 2
    nose, neck = found[0], found[1]
    assert np.allclose(nose[:2], [left + 10 * scale, top + 20 * scale])
    assert np.allclose(neck[:2], [left + (85 + 100) / 2 * scale, top + (120 + 140) / 2 * scale])
    # OpenPose counts from the right shoulder, COCO from the left
    assert np.allclose(found[2, :2], [left + 100 * scale, top + 140 * scale])
    assert np.allclose(found[17, :2], [left + 55 * scale, top + 80 * scale])
    assert np.allclose(found[:, 2], .9)
    # Red first, unlike the search
    assert np.allclose(seen[0][0, :, 192, 144], [(1 - .485) / .229, -.456 / .224, -.406 / .225], atol=1e-5)


def test_the_skeleton_looks_like_the_one_of_the_mac():
    person = np.array([[256., 60 + 20 * i, .9 if i in (0, 1, 2) else .1] for i in range(18)])
    drawing = worker.skeleton((512, 512), [person])
    assert drawing.getpixel((256, 60)) == (255, 0, 0)             # joint 0: hue 0
    assert drawing.getpixel((256, 80)) == (255, 85, 0)            # joint 1: hue 1/18
    assert drawing.getpixel((256, 90)) == (153, 0, 0)             # bone 0 (neck to shoulder), darker
    assert drawing.getpixel((256, 70)) == (0, 0, 153)             # bone 12 (neck to nose): hue 2/3
    assert drawing.getpixel((256, 200)) == (0, 0, 0) == drawing.getpixel((10, 10))
    person[:, 2] = .1
    with pytest.raises(worker.NoSubject):
        worker.skeleton((64, 64), [person])
    find, _ = person_finder()
    with pytest.raises(worker.NoSubject):
        worker.answer("pose", "pose", picture(), [find, None])


def test_a_pose_map_has_the_size_of_the_picture():
    find, _ = person_finder((320, 240, 200, 400, .9))
    estimate, _ = pose_reader({k: (100 + 5 * k, 50 + 15 * k) for k in range(17)})
    with Image.open(io.BytesIO(worker.answer("pose", "pose", picture((640, 480)), [find, estimate]))) as image:
        assert image.size == (640, 480) and image.mode == "RGB" and np.asarray(image).any()


# ---- depth ----------------------------------------------------------------------------------------
def test_depth_near_is_white():
    def answer(x):
        return [np.tile(np.linspace(-3, 7, x.shape[3], dtype=np.float32), (1, x.shape[2], 1))]
    estimate, seen = model(answer)
    with Image.open(io.BytesIO(worker.answer("depth", "depth", picture((640, 480)), [estimate]))) as image:
        pixels = np.asarray(image)
    assert pixels.shape == (480, 640, 3) and (pixels[..., 0] == pixels[..., 2]).all()
    assert pixels[:, 0].max() <= 2 and pixels[:, -1].min() >= 253 and abs(int(pixels[200, 320, 0]) - 128) < 3
    assert seen[0].shape == (1, 3, 518, 686)
    assert worker.depth_canvas((480, 640)) == (518, 686) and max(worker.depth_canvas((4000, 400))) <= 1554
    level, _ = model(lambda x: [np.ones((1, *x.shape[2:]), np.float32)])
    assert not np.asarray(worker.depth_map(Image.new("RGB", (50, 50)), level)).any()


# ---- faces ----------------------------------------------------------------------------------------
def face_finder(*found):
    """YuNet's twelve answers; found: stride, column, row, dx, dy, width, height, chance."""
    names = [f"{name}_{stride}" for name in ("cls", "obj", "bbox", "kps") for stride in (8, 16, 32)]

    def answer(x):
        assert x.shape == (1, 3, 640, 640)
        out = {name: np.zeros((1, (640 // int(name.split("_")[1]))**2, dict(cls=1, obj=1, bbox=4, kps=10)[name.split("_")[0]]),
                              np.float32) for name in names}
        for stride, column, row, dx, dy, w, h, sure in found:
            cell = row * (640 // stride) + column
            out[f"cls_{stride}"][0, cell] = out[f"obj_{stride}"][0, cell] = sure
            out[f"bbox_{stride}"][0, cell] = dx, dy, np.log(w / stride), np.log(h / stride)
        return [out[name] for name in names]
    return model(answer, shape=(1, 3, 640, 640), outputs=names)


def test_faces_are_decoded_and_doubles_dropped():
    find, seen = face_finder((16, 10, 5, .5, .25, 64, 80, .9), (16, 11, 5, -.4, .25, 64, 80, .8),
                             (8, 60, 20, 0, 0, 40, 40, .7), (32, 15, 10, 0, 0, 90, 90, .5))
    boxes = worker.faces(Image.new("RGB", (1280, 640), (255, 0, 0)), find)
    # Halved to 640 x 320: middle (10.5 * 16, 5.25 * 16) = (168, 84)
    assert np.allclose(boxes, [[136 / 640, 44 / 320, 64 / 640, 80 / 320], [460 / 640, 140 / 320, 40 / 640, 40 / 320]], atol=1e-6)
    assert seen[0][0, :, 10, 10].tolist() == [0, 0, 255] and not seen[0][0, :, 400].any()
    # A small picture is not enlarged; a face at the edge is cut there
    find, _ = face_finder((32, 0, 0, 0, 0, 100, 100, 1))
    assert np.allclose(worker.faces(Image.new("RGB", (200, 100)), find), [[0, 0, .25, .5]])


# ---- pictures from outside ---------------------------------------------------------------------------
def test_pictures_are_bounded_and_upright(monkeypatch):
    with pytest.raises(worker.Unreadable):
        worker.read_picture(b"not a picture")
    monkeypatch.setattr(worker, "PIXELS", 1000)
    with pytest.raises(worker.Unreadable):
        worker.read_picture(picture())
    monkeypatch.undo()
    turned = Image.new("RGB", (40, 20))
    exif = turned.getexif()
    exif[0x0112] = 6
    output = io.BytesIO()
    turned.save(output, "JPEG", exif=exif)
    assert worker.read_picture(output.getvalue()).size == (20, 40)
    assert max(worker.read_picture(picture((5000, 100))).size) == 4096


# ---- the catalog -----------------------------------------------------------------------------------
@pytest.mark.skipif(sys.platform == "win32", reason="a stand-in with a shebang")
def test_a_picture_never_starts_another_program(tmp_path, monkeypatch):
    """Pillow gives PostScript to Ghostscript, whatever the name of the file says."""
    from PIL import EpsImagePlugin

    program = tmp_path/"gs"
    program.write_text(f"#!/bin/sh\ntouch {tmp_path}/started\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    monkeypatch.setattr(EpsImagePlugin, "gs_binary", None)
    monkeypatch.setattr(EpsImagePlugin, "gs_windows_binary", None)
    eps = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 10 10\n%%EndComments\nshowpage\n%%EOF\n"
    with pytest.raises(worker.Unreadable):
        worker.read_picture(eps)
    assert not (tmp_path/"started").exists()
    for kind in ("PNG", "JPEG", "WEBP", "TIFF", "GIF", "BMP", "HEIF"):
        if kind == "HEIF":
            pytest.importorskip("pillow_heif").register_heif_opener()
        assert worker.read_picture(picture(kind=kind)).size == (320, 240)


def test_entries_are_pinned_and_only_for_pcs():
    cat = catalog.load()
    entries = [e for e in cat.entries if e.backend == "vision"]
    assert {e.id for e in entries} == set(onnx_vision.MODELS.values())
    for entry in entries:
        assert set(entry.platforms) == PC | ({"macos-x64"} if entry.id == onnx_vision.MODELS["depth"] else set()) and entry.role == "vision" and entry.bundle == "optional"
        assert not entry.license["requires_acceptance"] and compatibility.adapter(entry).probe == "package"
        for part in entry.files:
            assert len(part.url.split("/resolve/")[1].split("/")[0]) == 40 and len(part.sha256) == 64
            assert cat.url_allowed(part.url) and not part.executable and not part.unpack
    # The worker takes the files in the order of the catalog
    assert [p.path for p in cat.get(onnx_vision.MODELS["ocr"]).files] == [
        "text_detection.onnx", "text_recognition.onnx", "text_recognition.yml"]
    assert [p.path for p in cat.get(onnx_vision.MODELS["pose"]).files] == ["yolox_l.onnx", "dw-ll_ucoco_384.onnx"]
    assert set(cat.get("wav2lip-96").platforms) == PC | {"macos-arm64", "macos-x64"}


# ---- the server ------------------------------------------------------------------------------------
@pytest.fixture
def pc(client, monkeypatch):
    """Studio on a Linux computer."""
    studio = client.app.state.studio
    monkeypatch.setattr(type(studio.models), "platform", property(lambda _: "linux-x64"))
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *a: None)
    with platform_support.simulate_os("linux"):
        yield studio
        onnx_vision.close()


def varint(value):
    result = bytearray()
    while value > 127:
        result.append(value & 127 | 128)
        value >>= 7
    return bytes([*result, value])


def field(number, value):
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    value = value.encode() if isinstance(value, str) else value
    return varint(number << 3 | 2) + varint(len(value)) + value


def average_model():
    """An ONNX file by hand: the average of the three colors, as (1, height, width)."""
    def value(name, *edges):
        shape = b"".join(field(1, field(1, v) if isinstance(v, int) else field(2, v)) for v in edges)
        return field(1, name) + field(2, field(1, field(1, 1) + field(2, shape)))
    axes = field(1, "axes") + field(8, 1) + field(20, 7)
    keep = field(1, "keepdims") + field(3, 0) + field(20, 2)
    node = field(1, "pixels") + field(2, "depth") + field(4, "ReduceMean") + field(5, axes) + field(5, keep)
    graph = (field(1, node) + field(2, "average") + field(11, value("pixels", 1, 3, "h", "w"))
             + field(12, value("depth", 1, "h", "w")))
    return field(1, 8) + field(7, graph) + field(8, field(2, 13))


def install(studio, monkeypatch, kind, *contents):
    manager = studio.models
    entry = manager.cat.get(onnx_vision.MODELS[kind])
    contents = contents or [part.path.encode() for part in entry.files]
    parts = tuple(replace(part, size=len(content), sha256=hashlib.sha256(content).hexdigest())
                  for part, content in zip(entry.files, contents, strict=True))
    entry = replace(entry, files=parts)
    monkeypatch.setattr(manager, "cat", replace(manager.cat, entries=tuple(
        entry if e.id == entry.id else e for e in manager.cat.entries)))
    for part, content in zip(parts, contents):
        path = manager.dirs.target(entry, part)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        manager.record_verified(path, part.sha256)
    return entry


@pytest.mark.parametrize("action,kind", [("ocr", "ocr"), ("foreground", "cutout"), ("subject8", "cutout"),
                                         ("pose", "pose"), ("depth", "depth")])
def test_a_missing_model_is_named_in_both_languages(pc, action, kind):
    name = pc.models.cat.get(onnx_vision.MODELS[kind]).name
    for lang, words in (("en", "Install it under Models."), ("de", "Installiere es unter Modelle.")):
        text = i18n.msg(f"vision.install.{kind}", lang, name=name)
        assert name in text and words in text and "Mac" not in text
    with pytest.raises(HTTPException) as caught:
        workflows.vision(b"", action, pc.models)
    assert caught.value.status_code == 409 and caught.value.detail == i18n.msg(f"vision.install.{kind}", name=name)


def test_the_page_gets_the_name_of_the_missing_model(client, pc):
    for lang, words in (("en", "Install it under Models"), ("de", "unter Modelle")):
        response = client.post("/api/workspace/vision/ocr", content=picture(), headers={"X-Cloudfree-Lang": lang})
        assert response.status_code == 409 and "PP-OCRv6" in response.text and words in response.text


def test_a_mac_never_asks_for_these_models(client, monkeypatch):
    monkeypatch.setattr(onnx_vision, "run", lambda *_: pytest.fail("models on a Mac"))
    monkeypatch.setattr(workflows, "output", lambda command, data, cancel: data)
    with platform_support.simulate_os("macos"):
        assert workflows.vision(b"image", "foreground").body == b"image"


def test_a_real_process_answers_and_stays_for_the_next_picture(client, pc, monkeypatch):
    entry = install(pc, monkeypatch, "depth", average_model())
    source = Image.new("RGB", (280, 280))
    source.paste("white", (140, 0, 280, 280))
    data = io.BytesIO()
    source.save(data, "PNG")
    answer = workflows.vision(data.getvalue(), "depth", pc.models)
    process = onnx_vision._worker.proc
    with Image.open(io.BytesIO(answer.body)) as image:
        assert image.size == (280, 280) and image.getpixel((20, 100)) == (0, 0, 0)
        assert min(image.getpixel((260, 100))) >= 254
    with pytest.raises(HTTPException) as caught:
        workflows.vision(b"no picture", "depth", pc.models)
    assert caught.value.detail == i18n.msg("vision.unreadable")
    workflows.vision(data.getvalue(), "depth", pc.models)
    assert onnx_vision._worker.proc is process and process.poll() is None
    onnx_vision.close()
    assert process.poll() is not None and not list(pc.settings.work_dir.glob("eingabe-*"))
    # The worker itself refuses a file that changed after the check
    path = pc.models.dirs.target(entry, entry.files[0])
    path.write_bytes(average_model() + b" ")
    monkeypatch.setattr(pc.models, "entry_verified", lambda _: True)
    with pytest.raises(HTTPException) as caught:
        workflows.vision(data.getvalue(), "depth", pc.models)
    assert caught.value.detail == i18n.msg("vision.failed", name=entry.name) and onnx_vision._worker is None


SCRIPT = """
import json, sys, time
while line := sys.stdin.buffer.readline():
    request = json.loads(line)
    data = sys.stdin.buffer.read(request["size"])
    if data == b"sleep":
        time.sleep(60)
    header, result = {"text": ({"size": 7}, "Grüße".encode()), "blank": ({"size": 1}, b" "),
                      "none": ({"error": "subject"}, b""), "bad": ({"error": "failed"}, b"")}[data.decode()]
    sys.stdout.buffer.write(json.dumps(header).encode() + b"\\n" + result)
    sys.stdout.buffer.flush()
"""


@pytest.fixture
def scripted(pc, monkeypatch):
    install(pc, monkeypatch, "ocr")
    monkeypatch.setattr(onnx_vision, "command", lambda *_: [sys.executable, "-c", SCRIPT])
    return pc


def test_results_and_errors_of_the_route(client, scripted):
    def ask(data):
        return client.post("/api/workspace/vision/ocr", content=data, headers={"X-Cloudfree-Lang": "en"})
    assert ask(b"text").json() == {"text": "Grüße"}
    for data, key in ((b"blank", "workspace.empty"), (b"none", "workspace.subject")):
        response = ask(data)
        assert response.status_code == 422 and i18n.msg(key, "en") in response.json()["detail"]
    assert "PP-OCRv6" in ask(b"bad").json()["detail"]
    entry = scripted.models.cat.get(onnx_vision.MODELS["ocr"])
    assert scripted.models.state.probes[entry.id]["result"] == "passed"


def scan(pages=3):
    """A PDF without any text."""
    data = io.BytesIO()
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(200, 200)
    writer.write(data)
    return data.getvalue()


READER = """
import json, sys, time
out = sys.stdout.buffer
while line := sys.stdin.buffer.readline():
    sys.stdin.buffer.read(json.loads(line)["size"])
    for page in (1, 2, 3):
        out.write(json.dumps({"page": page}).encode() + b"\\n")
    text = "[1]\\nKaufvertrag über ein Fahrrad\\n\\n[3]\\nPreis 340 €".encode()
    out.write(json.dumps({"size": len(text)}).encode() + b"\\n" + text)
    out.flush()
"""


def test_a_scan_in_the_chat_is_read_with_its_page_numbers(client, scripted, monkeypatch):
    monkeypatch.setattr(onnx_vision, "command", lambda *_: [sys.executable, "-c", READER])
    told = []
    publish = scripted.bus.publish
    monkeypatch.setattr(scripted.bus, "publish", lambda name, data: (told.append((name, data)), publish(name, data)))
    data, headers = scan(), {"X-Cloudfree-Lang": "en"}
    refused = client.post("/api/dokumente?name=Vertrag.pdf", content=data, headers=headers)
    assert refused.status_code == 422 and refused.json() == {
        "detail": i18n.msg("workspace.scan", "en"), "code": "scan", "scan": {"pages": 3, "model": None}}
    read = client.post("/api/workspace/vision/document?name=Vertrag.pdf&id=mine", content=data, headers=headers)
    assert read.status_code == 201, read.text
    doc = read.json()
    assert (doc["name"], doc["kind"], doc["pages_total"], doc["original"]) == ("Vertrag.pdf", "pdf", 3, True)
    assert [e[1] for e in told if e[0] == "recognition"] == [
        {"id": "mine", "page": n, "pages": 3} for n in (1, 2, 3)]
    whole = client.get(f"/api/dokumente/{doc['id']}").json()
    assert whole["pages"] == [{"n": 1, "text": "Kaufvertrag über ein Fahrrad"}, {"n": 2, "text": ""},
                              {"n": 3, "text": "Preis 340 €"}]
    assert client.get(f"/api/dokumente/{doc['id']}/original").content == data
    # What is no scan is refused or read as always
    other = client.post("/api/workspace/vision/document?name=a.pdf", content=b"%PDF-1.4 damaged", headers=headers)
    assert other.status_code == 422 and "scan" not in other.json()


def test_what_the_chat_says_about_a_scan(client, pc, monkeypatch):
    def answer(data=None, lang="en"):
        response = client.post("/api/dokumente?name=a.pdf", content=data or scan(), headers={"X-Cloudfree-Lang": lang})
        assert response.status_code == 422 and response.json()["code"] == "scan"
        assert response.json()["detail"].startswith(i18n.msg("workspace.scan", lang))
        return response.json()

    entry = pc.models.cat.get(onnx_vision.MODELS["ocr"])
    assert answer()["scan"] == {"pages": 3, "model": {"id": entry.id, "size_bytes": entry.size}}
    for lang, words in (("en", "at most 25 pages, and this PDF has 26"), ("de", "höchstens 25 Seiten, und dieses PDF hat 26")):
        many = answer(scan(26), lang)
        assert words in many["detail"] and many["scan"] is None
    big = answer(scan() + b"\n%" + b" " * (22 * 1000**2))
    assert "up to 20 MB, and this one has 22 MB" in big["detail"] and big["scan"] is None
    with platform_support.simulate_os("macos"):
        assert answer()["scan"] == {"pages": 3, "model": None}

    # Offline and Enterprise download nothing, unless the policy approves this model
    def here(mode, **policy):
        monkeypatch.setenv("STUDIO_MODE", mode)
        monkeypatch.setenv("STUDIO_ENTERPRISE", "1" if mode == "enterprise" else "")
        monkeypatch.setenv("STUDIO_POLICY", json.dumps(policy))
        with i18n.use_lang("en"):
            answer = workflows.scan_answer(pc.models, 3, 10)
        return answer["detail"], answer["scan"]
    monkeypatch.setenv("STUDIO_BROKER", "broker")
    for detail, offer in (here("offline"), here("enterprise", tools=["vision"])):
        assert "downloads nothing" in detail and entry.name in detail and offer is None
    assert here("enterprise", tools=["vision"], downloads=[entry.id])[1]["model"]["id"] == entry.id
    for policy in ({}, {"tools": ["image"]}, {"tools": ["vision"], "profile": "high"}):
        detail, offer = here("enterprise", **policy)
        assert "not approved" in detail and offer is None


def test_a_scan_whose_reader_was_stopped_is_not_attached(client, scripted, settings, monkeypatch):
    monkeypatch.setattr(onnx_vision, "command", lambda *_: [sys.executable, "-c", "import time; time.sleep(60)"])

    async def left(_):
        return True
    monkeypatch.setattr(workflows.Request, "is_disconnected", left)
    began = time.monotonic()
    response = client.post("/api/workspace/vision/document?name=a.pdf", content=scan())
    assert response.status_code == 499 and time.monotonic() - began < 20 and onnx_vision._worker is None
    assert not list(settings.data_path("documents").glob("*"))


def test_cancel_and_time_limit_end_the_process(scripted, monkeypatch):
    cancel = threading.Event()
    threading.Timer(.3, cancel.set).start()
    began = time.monotonic()
    with pytest.raises(HTTPException) as caught:
        onnx_vision.run(scripted.models, "ocr", b"sleep", cancel)
    assert caught.value.status_code == 499 and time.monotonic() - began < 10 and onnx_vision._worker is None
    monkeypatch.setitem(onnx_vision.SECONDS, "ocr", .3)
    with pytest.raises(HTTPException) as caught:
        with i18n.use_lang("en"):  # the language of the request, not the stored one
            onnx_vision.run(scripted.models, "ocr", b"sleep")
    assert caught.value.status_code == 504 and onnx_vision._worker is None
    assert caught.value.detail == i18n.msg("vision.time", "en")


@pytest.mark.skipif(sys.platform == "win32", reason="process groups")
def test_a_program_the_worker_started_ends_with_it(scripted, monkeypatch, tmp_path):
    """It holds the pipe open: only the worker would end, and the page would wait for the other one."""
    note = tmp_path/"pid"
    monkeypatch.setattr(onnx_vision, "command", lambda *_: [sys.executable, "-c", f"""
import pathlib, subprocess
pathlib.Path({str(note)!r}).write_text(str(subprocess.Popen(["/bin/sleep", "20"]).pid))
"""])
    monkeypatch.setitem(onnx_vision.SECONDS, "ocr", 1)
    began = time.monotonic()
    with pytest.raises(HTTPException) as caught:
        onnx_vision.run(scripted.models, "ocr", b"x")
    assert caught.value.detail == i18n.msg("vision.time") and time.monotonic() - began < 10
    until = time.monotonic() + 5
    while not process_gone(int(note.read_text())) and time.monotonic() < until:
        time.sleep(.05)
    assert process_gone(int(note.read_text()))


def test_the_process_ends_when_nobody_asks_again(scripted, monkeypatch):
    monkeypatch.setattr(onnx_vision, "IDLE", .1)
    onnx_vision.run(scripted.models, "ocr", b"text")
    until = time.monotonic() + 10
    while onnx_vision._worker is not None and time.monotonic() < until:
        time.sleep(.05)
    assert onnx_vision._worker is None


def test_too_little_memory_and_a_policy_stop_it(pc, monkeypatch):
    install(pc, monkeypatch, "ocr")
    monkeypatch.setattr(pc.betrieb, "memory_gate", lambda *a: ("memory", "Not enough memory"))
    with pytest.raises(HTTPException) as caught:
        onnx_vision.run(pc.models, "ocr", b"text")
    assert caught.value.status_code == 409 and caught.value.detail == "Not enough memory"

    def refuse(path):
        raise PermissionError("not approved")
    monkeypatch.setattr(enterprise, "verify_component", refuse)
    with pytest.raises(HTTPException) as caught:
        onnx_vision.command(pc.models, "ocr")
    assert caught.value.status_code == 409 and caught.value.detail == "not approved"


def test_an_idle_chat_model_makes_room_and_a_busy_one_stays(client, scripted, monkeypatch):
    studio, unloaded = scripted, []
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *a: None if unloaded else ("memory", "Not enough memory"))

    async def unload(reason=None):
        assert studio.workbench.holder is not None  # no answer loads it again meanwhile
        unloaded.append(reason)
        return True
    monkeypatch.setattr(studio.llm, "unload", unload)
    ask = lambda: client.post("/api/workspace/vision/ocr", content=b"text")  # noqa: E731
    # Somebody waits for an answer or a picture
    assert studio.workbench.try_acquire(Holder("text", "chat"))
    assert (ask().status_code, ask().json()["detail"], unloaded) == (409, "Not enough memory", [])
    studio.workbench.release()
    # Unloading would not be enough
    monkeypatch.setattr(workflows, "could_fit", lambda *a: False)
    assert (ask().status_code, unloaded) == (409, [])
    monkeypatch.setattr(workflows, "could_fit", lambda *a: True)
    assert ask().json() == {"text": "Grüße"} and unloaded == ["bild"] and studio.workbench.holder is None
    # The next part of a cut-out finds the model still loaded
    unloaded.append("still short")
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *a: ("memory", "Not enough memory"))
    assert ask().json() == {"text": "Grüße"} and len(unloaded) == 2


# ---- lip sync ---------------------------------------------------------------------------------------
def test_lip_sync_finds_faces_with_yunet(pc, monkeypatch):
    with pytest.raises(HTTPException) as caught:
        lipsync.detector(pc.models)
    assert caught.value.detail == i18n.msg("vision.install.faces", name="YuNet")
    entry = install(pc, monkeypatch, "faces")
    argv = lipsync.detector(pc.models)
    assert argv[:2] == [sys.executable, "-IB"] and argv[3].endswith("onnx_vision_worker.py")
    assert argv[4:] == ["faces", str(pc.models.dirs.target(entry, entry.files[0])), entry.files[0].sha256]
    with platform_support.simulate_os("macos"):
        assert lipsync.detector()[-1] == "faces" and "onnx_vision" not in str(lipsync.detector())


def test_a_missing_face_model_is_said_before_the_film_is_read(pc, monkeypatch, tmp_path):
    import asyncio

    entry = pc.models.cat.get("wav2lip-96")
    monkeypatch.setattr(pc.models, "entry_verified", lambda e: e.id == entry.id)
    monkeypatch.setattr(pc.models.state, "license_accepted", lambda e: True)
    body = SimpleNamespace(rights=True, kind="video", pixels=512, zoom=1, targets=[], focus=None, pcm_bytes=0,
                           resume=False, container="mp4", guides=[], prepared=False, audio_guide=False)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(native_media.render(pc, body, tmp_path, threading.Event(), lambda *a, **k: None, entry))
    assert "YuNet" in caught.value.detail


def test_the_face_protocol_is_the_one_of_the_mac(monkeypatch, capsysbinary):
    """A 4-byte length and a picture in, one line with the boxes out (lipsync.detect)."""
    find, _ = face_finder((16, 10, 5, .5, .25, 64, 80, .9))
    monkeypatch.setattr(worker, "load", lambda kind, files: [find])
    monkeypatch.setattr(sys, "argv", ["worker", "faces", "file", "0"])
    data = picture((640, 320), kind="JPEG")
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO((struct.pack("<I", len(data)) + data) * 2)))
    worker.main()
    first, second = capsysbinary.readouterr().out.splitlines()
    assert first == second and np.allclose(json.loads(first), [[136 / 640, 44 / 320, .1, .25]], atol=1e-6)


# ---- the rest of the server ------------------------------------------------------------------------
def test_a_scan_in_the_chat_points_to_the_text_recognition(monkeypatch):
    for system, key in (("macos", "docs.scan_mac"), ("windows", "docs.scan_pc"), ("linux", "docs.scan_pc")):
        with platform_support.simulate_os(system):
            assert documents._scan_error().key == key
    assert "Mac" not in i18n.msg("docs.scan_pc", "en") + i18n.msg("docs.scan_pc", "de")


def test_the_worker_needs_nothing_from_studio():
    done = subprocess.run([sys.executable, "-IB", "-c",
                           "import sys, runpy; runpy.run_path(sys.argv[1], run_name='worker');"
                           "assert not [m for m in sys.modules if m.startswith(('studio_server', 'cv2', 'scipy', 'yaml'))]",
                           worker.__file__], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
