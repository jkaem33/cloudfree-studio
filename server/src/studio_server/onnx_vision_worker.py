"""Text, cut-outs, poses, depth and faces in a picture, for Windows and Linux. Isolated CPU process.

On a Mac vision.swift does this work with Apple's Vision. Here ONNX Runtime runs pinned models from the
catalog. The process gets the files with their checksums on the command line, reads each one once and
builds the session from exactly the bytes it has checked. No network, no executable model code.

    onnx_vision_worker.py KIND FILE SHA256 [FILE SHA256 ...]

KIND `faces` speaks the protocol of `studio-vision faces` (lipsync.detect): a 4-byte length and a picture
in, one JSON line with the boxes out. Every other kind reads a JSON line {"action", "size"} and the file,
and answers with a JSON line {"size"} and the result, or {"error": "subject" | "unreadable" | "failed"}.
Before that, `ocr` writes a line {"page"} for each page of a PDF it begins with.

Imports nothing from Studio: only NumPy, Pillow, ONNX Runtime and, for PDFs, pypdfium2.
"""
import colorsys
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

MEAN = np.array((.485, .456, .406), np.float32)
STD = np.array((.229, .224, .225), np.float32)
SIDE = 4096          # longest side of a picture, as in vision.swift
PIXELS = 100_000_000
PDF_PAGES = 25       # as in vision.swift
PDF_SIDE = 2200      # longest side of a rendered page, as in vision.swift
PDF_TEXT = 10        # a page with this many letters has a text of its own
REQUEST = 64 * 1024**2


class NoSubject(Exception):
    """Nothing in the picture to cut out, or no person."""


class Unreadable(Exception):
    """Not a picture or PDF that this process can open."""


# ---- models ---------------------------------------------------------------------------------
class Model:
    """An ONNX Runtime session with one picture as its input."""
    TYPES = {"tensor(float)": np.float32, "tensor(float16)": np.float16}

    def __init__(self, session):
        self.session = session
        self.input, = session.get_inputs()
        self.outputs = [value.name for value in session.get_outputs()]

    def __call__(self, tensor):
        feed = {self.input.name: np.ascontiguousarray(tensor, dtype=self.TYPES[self.input.type])}
        result = {}
        for name, value in zip(self.outputs, self.session.run(None, feed), strict=True):
            result[name] = np.asarray(value, dtype=np.float32)
            if not np.isfinite(result[name]).all():
                raise ValueError("output is not finite")
        return result

    def edges(self, height, width):
        """The size the graph asks for; `height` and `width` where it leaves them open."""
        return tuple(v if isinstance(v, int) and v > 0 else usual
                     for v, usual in zip(self.input.shape[2:], (height, width), strict=True))


def session(content):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = min(8, max(1, (os.cpu_count() or 4) // 2))
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    return ort.InferenceSession(content, options, providers=["CPUExecutionProvider"])


def checked(path, digest):
    """The bytes of a model file, if they are the ones from the catalog."""
    path = Path(path)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("model file is a link")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != digest:
        raise ValueError("model file has changed")
    return content


# ---- pictures -------------------------------------------------------------------------------
def read_picture(data):
    """An upright picture, at most SIDE pixels long."""
    # Only formats that Pillow reads itself: for others it starts programs of the system (EPS: Ghostscript)
    formats = ["PNG", "JPEG", "WEBP", "GIF", "TIFF", "BMP", "AVIF"]
    try:
        try:
            from pillow_heif import register_heif_opener
            register_heif_opener()
            formats.append("HEIF")
        except ImportError:
            pass
        image = Image.open(io.BytesIO(data), formats=formats)
        if image.width * image.height > PIXELS:
            raise Unreadable
        image.draft("RGB", (SIDE, SIDE))
        image = ImageOps.exif_transpose(image)
        profile = image.info.get("icc_profile") if image.mode in ("RGB", "RGBA") else None
        image = image.convert("RGBA" if image.has_transparency_data else "RGB")
        image.thumbnail((SIDE, SIDE), Image.Resampling.LANCZOS)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise Unreadable from exc
    image.info = {"icc_profile": profile} if profile else {}
    return image


def flat(image):
    """Without transparency: what lies under it is not part of the picture."""
    if image.mode != "RGBA":
        return image.convert("RGB")
    paper = Image.new("RGB", image.size, "white")
    paper.paste(image, mask=image.getchannel("A"))
    return paper


def tensor(pixels, mean=MEAN, std=STD):
    """Height x width x 3 bytes -> 1 x 3 x height x width, normalized."""
    return ((np.asarray(pixels, np.float32) / 255 - mean) / std).transpose(2, 0, 1)[None]


def png(image, **options):
    output = io.BytesIO()
    image.save(output, "PNG", **options)
    return output.getvalue()


def overlaps(box, others):
    """Intersection over union of one box with many: x1, y1, x2, y2."""
    low, high = np.maximum(box[:2], others[:, :2]), np.minimum(box[2:], others[:, 2:])
    common = np.prod(np.maximum(0, high - low), axis=1)
    area = np.prod(box[2:] - box[:2])
    return common / np.maximum(1e-9, area + np.prod(others[:, 2:] - others[:, :2], axis=1) - common)


def suppress(boxes, scores, limit, most=32):
    """Non-maximum suppression: indices of the boxes that stay, best first."""
    order = np.argsort(-scores, kind="stable")
    kept = []
    while len(order) and len(kept) < most:
        best, order = order[0], order[1:]
        kept.append(int(best))
        order = order[overlaps(boxes[best], boxes[order]) <= limit]
    return kept


def parts(mask):
    """Connected parts of a mask (8 neighbors), each as its runs: rows, first columns, columns after the last."""
    wide = np.zeros((mask.shape[0], mask.shape[1] + 2), np.int8)
    wide[:, 1:-1] = mask
    step = np.diff(wide, axis=1)
    rows, starts = np.nonzero(step == 1)
    ends = np.nonzero(step == -1)[1]
    parent = list(range(len(rows)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    first = np.searchsorted(rows, np.arange(mask.shape[0] + 1)).tolist()
    left, right = starts.tolist(), ends.tolist()
    for y in range(1, mask.shape[0]):
        i, j = first[y - 1], first[y]
        while i < first[y] and j < first[y + 1]:
            if left[i] <= right[j] and left[j] <= right[i]:
                parent[root(j)] = root(i)
            if right[i] < right[j]:
                i += 1
            else:
                j += 1
    names = np.array([root(i) for i in range(len(rows))], dtype=np.int64)
    order = np.argsort(names, kind="stable")
    cuts = np.flatnonzero(np.diff(names[order])) + 1
    return [(rows[k], starts[k], ends[k]) for k in np.split(order, cuts)] if len(rows) else []


# ---- text -----------------------------------------------------------------------------------
# PostProcess of PP-OCRv6_small_det (inference.yml)
DB_PIXEL, DB_BOX, DB_UNCLIP, DB_MOST = .2, .45, 1.4, 3000
DB_SIDE = 2048
LINE = 48            # height of a line for the recognition
LINE_WIDTHS = 320, 3200
SURE = .5            # a line below this is a guess


def characters(content):
    """The `character_dict` of PP-OCR's inference.yml: a plain list, one character per line."""
    found = []
    inside = False
    for line in content.decode("utf-8").split("\n"):
        line = line.rstrip("\r")
        if not inside:
            inside = line.strip() == "character_dict:"
            continue
        item = re.fullmatch(r"\s*- (.+)", line)
        if not item:
            break
        value = item[1]
        if value[0] == value[-1] == "'" and len(value) > 1:
            value = value[1:-1].replace("''", "'")
        elif value[0] == value[-1] == '"' and len(value) > 1:
            value = json.loads(value)
        found.append(value)
    if not found:
        raise ValueError("no character list")
    return found


def text_canvas(size):
    """Size for the detection: that of the picture in steps of 32, at most DB_SIDE."""
    scale = max(1, 64 / min(size))
    scale = min(scale, DB_SIDE / max(size))
    return tuple(max(32, round(v * scale / 32) * 32) for v in size)


def hull(points):
    points = sorted(set(map(tuple, points)))
    if len(points) < 3:
        return np.array(points, float)

    def side(points):
        chain = []
        for p in points:
            while len(chain) > 1 and ((chain[-1][0] - chain[-2][0]) * (p[1] - chain[-2][1])
                                      - (chain[-1][1] - chain[-2][1]) * (p[0] - chain[-2][0])) <= 0:
                chain.pop()
            chain.append(p)
        return chain[:-1]

    return np.array(side(points) + side(points[::-1]), float)


def smallest_rectangle(points):
    """The rectangle with the least area around the points: center, directions (2 x 2), lengths."""
    outline = hull(points)
    edges = np.roll(outline, -1, axis=0) - outline
    lengths = np.hypot(*edges.T)
    edges = edges[lengths > 0] / lengths[lengths > 0, None]
    if not len(edges):
        return outline[0], np.eye(2), np.zeros(2)
    best = None
    for along in edges:
        axes = np.array((along, (-along[1], along[0])))
        spread = outline @ axes.T
        low, high = spread.min(axis=0), spread.max(axis=0)
        area = np.prod(high - low)
        if best is None or area < best[0] - 1e-9:
            best = area, (low + high) / 2 @ axes, axes, high - low
    return best[1:]


def corners(center, axes, lengths):
    """Top left, top right, bottom right, bottom left."""
    half = axes * lengths[:, None] / 2
    points = sorted((center + a * half[0] + b * half[1] for a in (-1, 1) for b in (-1, 1)), key=lambda p: p[0])
    left, right = (sorted(pair, key=lambda p: p[1]) for pair in (points[:2], points[2:]))
    return np.array((left[0], right[0], right[1], left[1]))


def filling(chances, center, axes, lengths):
    """Average probability inside a rectangle."""
    points = corners(center, axes, lengths)
    x1, y1 = np.maximum(0, np.floor(points.min(axis=0))).astype(int)
    x2, y2 = np.ceil(points.max(axis=0)).astype(int) + 1
    area = chances[y1:y2, x1:x2]
    y, x = np.mgrid[y1:y1 + area.shape[0], x1:x1 + area.shape[1]]
    near = np.stack((x - center[0], y - center[1]), -1) @ axes.T
    inside = (np.abs(near) <= lengths / 2 + 1e-6).all(axis=-1)
    return float(area[inside].mean()) if inside.any() else 0.


def text_boxes(chances, size):
    """DB post-processing: corners of the text lines in a picture of `size`, from the map of probabilities."""
    scale = np.array(size, float) / chances.shape[::-1]
    found = []
    for rows, starts, ends in parts(chances > DB_PIXEL)[:DB_MOST]:
        points = np.concatenate((np.stack((starts, rows), 1), np.stack((ends - 1, rows), 1)))
        center, axes, lengths = smallest_rectangle(points)
        if lengths.min() < 3 or filling(chances, center, axes, lengths) < DB_BOX:
            continue
        # The network learned shrunken lines: move every side out by area * ratio / perimeter
        lengths = lengths + np.prod(lengths) * DB_UNCLIP / lengths.sum()
        if lengths.min() < 5:
            continue
        found.append(np.clip(np.round(corners(center, axes, lengths) * scale), 0, size))
    return found


def in_lines(boxes):
    """Reading order: from top to bottom, boxes at one height from left to right. [[index, ...], ...]"""
    middle = [box[:, 1].mean() for box in boxes]
    height = [max(1., min(np.ptp(box[:, 1]), np.ptp(box[:, 0]))) for box in boxes]
    lines = []
    for i in sorted(range(len(boxes)), key=lambda i: middle[i]):
        if lines and abs(middle[i] - middle[lines[-1][0]]) < .5 * min(height[i], height[lines[-1][0]]):
            lines[-1].append(i)
        else:
            lines.append([i])
    return [sorted(line, key=lambda i: boxes[i][:, 0].min()) for line in lines]


def straighten(image, box):
    """The picture of one line, upright. A line much taller than wide runs upward: turn it."""
    a, b, c, d = box
    width = round(max(math.dist(a, b), math.dist(d, c)))
    height = round(max(math.dist(a, d), math.dist(b, c)))
    if min(width, height) < 2:
        return None
    line = image.transform((width, height), Image.Transform.QUAD, (*a, *d, *c, *b), Image.Resampling.BICUBIC)
    return line.transpose(Image.Transpose.ROTATE_90) if height >= 1.5 * width else line


def line_tensor(line):
    """48 pixels high, blue first, -1 to 1, zeros to the right up to at least 320."""
    width = min(LINE_WIDTHS[1], math.ceil(LINE * line.width / line.height))
    pixels = np.asarray(line.resize((width, LINE), Image.Resampling.BILINEAR), np.float32)[:, :, ::-1]
    result = np.zeros((1, 3, LINE, max(LINE_WIDTHS[0], width)), np.float32)
    result[0, :, :, :width] = ((pixels / 255 - .5) / .5).transpose(2, 0, 1)
    return result


def spell(chances, alphabet):
    """CTC: the best sign of every step, without repetitions and blanks (0). (text, average probability)"""
    if chances.shape[1] == len(alphabet) + 2:
        alphabet = [*alphabet, " "]
    elif chances.shape[1] != len(alphabet) + 1:
        raise ValueError("character list does not fit the model")
    best = chances.argmax(axis=1)
    fresh = best != 0
    fresh[1:] &= best[1:] != best[:-1]
    if not fresh.any():
        return "", 0.
    return "".join(alphabet[i - 1] for i in best[fresh]), float(chances[fresh, best[fresh]].mean())


def recognize(image, detect, read, alphabet):
    image = flat(image)
    canvas = text_canvas(image.size)
    # PP-OCR was trained on blue first with these very numbers
    pixels = np.asarray(image.resize(canvas, Image.Resampling.BILINEAR))[:, :, ::-1]
    chances, = detect(tensor(pixels)).values()
    chances = chances.reshape(canvas[::-1])
    boxes = text_boxes(chances, image.size)
    lines = []
    for line in in_lines(boxes):
        words = []
        for i in line:
            crop = straighten(image, boxes[i])
            if crop is None:
                continue
            signs, = read(line_tensor(crop)).values()
            text, sure = spell(signs[0], alphabet)
            if text.strip() and sure >= SURE:
                words.append(text.strip())
        if words:
            lines.append(" ".join(words))
    return "\n".join(lines)


def pdf_text(data, look, tell=lambda page: None):
    """Text of a PDF, page by page. `look(picture)` reads the pages that have none of their own,
    `tell(number)` hears which page it is at."""
    import pypdfium2

    try:
        pdf = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError as exc:  # damaged, or with a password
        raise Unreadable from exc
    try:
        if len(pdf) > PDF_PAGES:
            raise Unreadable
        pages = []
        for number in range(len(pdf)):
            tell(number + 1)
            page = pdf[number]
            words = page.get_textpage().get_text_bounded().replace("\r\n", "\n").strip()
            if sum(map(str.isalnum, words)) < PDF_TEXT:
                # At most PDF_SIDE pixels, whatever size the page claims to have
                scale = PDF_SIDE / max(1, *page.get_size())
                words = look(page.render(scale=scale).to_pil().convert("RGB"))
            page.close()
            if words:
                pages.append(f"[{number + 1}]\n{words}")
        return "\n\n".join(pages)
    except pypdfium2.PdfiumError as exc:
        raise Unreadable from exc
    finally:
        pdf.close()


# ---- cut-out --------------------------------------------------------------------------------
CUT = 1024
SUBJECTS = 8         # as many as the page offers
SPECK = .001         # smaller parts of the picture are no subject


def subject_mask(image, model):
    """How much of every pixel belongs to the subject: 0 to 1, CUT x CUT."""
    height, width = model.edges(CUT, CUT)
    pixels = flat(image).resize((width, height), Image.Resampling.BILINEAR)
    logits = list(model(tensor(pixels)).values())[-1].reshape(height, width)
    return 1 / (1 + np.exp(-np.clip(logits, -50, 50)))


def subjects(mask):
    """Separate parts of the mask, the largest first."""
    sized = [(int((ends - starts).sum()), (rows, starts, ends)) for rows, starts, ends in parts(mask > .5)]
    sized.sort(key=lambda v: -v[0])
    return [runs for size, runs in sized if size >= SPECK * mask.size][:SUBJECTS]


def fill(runs, shape):
    result = np.zeros(shape, bool)
    for y, start, end in zip(*runs):
        result[y, start:end] = True
    return result


def cut_out(image, model, number=0):
    """The picture with everything transparent but the subject (0), or but one separate part of it (1 to 8)."""
    mask = subject_mask(image, model)
    found = subjects(mask)
    if not found or number > len(found):
        raise NoSubject
    if number:
        own = fill(found[number - 1], mask.shape)
        # Its soft edge belongs to it, the other parts do not
        near = np.asarray(Image.fromarray(own).convert("L").filter(ImageFilter.MaxFilter(15))) > 0
        mask = mask * (near & (own | (mask <= .5)))
    alpha = Image.fromarray(np.rint(mask * 255).astype(np.uint8)).resize(image.size, Image.Resampling.BILINEAR)
    if image.mode == "RGBA":
        alpha = ImageChops.multiply(alpha, image.getchannel("A"))
    result = image.convert("RGB")
    result.putalpha(alpha)
    return result


# ---- pose -----------------------------------------------------------------------------------
PERSON, PERSON_SAME, JOINT = .3, .45, .3
# OpenPose order, as in vision.swift: nose, neck, right shoulder, elbow, wrist, left ..., right hip, knee, ankle,
# left ..., right eye, left eye, right ear, left ear. The numbers are the COCO points; the neck lies between 5 and 6.
JOINTS = (0, None, 6, 8, 10, 5, 7, 9, 12, 14, 16, 11, 13, 15, 2, 1, 4, 3)
LINKS = ((1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10), (1, 11),
         (11, 12), (12, 13), (1, 0), (0, 14), (14, 16), (0, 15), (15, 17))


def people(image, model):
    """YOLOX: boxes x1, y1, x2, y2 of the persons in the picture."""
    height, width = model.edges(640, 640)
    ratio = min(height / image.height, width / image.width)
    canvas = Image.new("RGB", (width, height), (114, 114, 114))
    canvas.paste(image.resize((max(1, int(image.width * ratio)), max(1, int(image.height * ratio))),
                              Image.Resampling.BILINEAR))
    # Blue first, 0 to 255
    raw, = model(np.asarray(canvas, np.float32)[:, :, ::-1].transpose(2, 0, 1)[None]).values()
    raw = raw.reshape(-1, raw.shape[-1])
    grid, strides = [], []
    for stride in (8, 16, 32):
        y, x = np.mgrid[:height // stride, :width // stride]
        grid.append(np.stack((x, y), -1).reshape(-1, 2))
        strides.append(np.full((x.size, 1), stride))
    grid, strides = np.concatenate(grid), np.concatenate(strides)
    scores = raw[:, 4] * raw[:, 5]
    keep = scores > PERSON
    middle = (raw[keep, :2] + grid[keep]) * strides[keep]
    half = np.exp(np.minimum(raw[keep, 2:4], 10)) * strides[keep] / 2
    boxes = np.concatenate((middle - half, middle + half), axis=1) / ratio
    return boxes[suppress(boxes, scores[keep], PERSON_SAME)]


def joints(image, box, model):
    """RTMPose: the 18 points of one person and how sure they are."""
    height, width = model.edges(384, 288)
    center = (box[:2] + box[2:]) / 2
    w, h = np.maximum(1, box[2:] - box[:2]) * 1.25
    span = np.array((w, w * height / width) if w > h * width / height else (h * width / height, h))
    size = np.array((width, height), float)
    step = span / size
    # Pixel i of the crop is pixel i * step + corner of the picture; Pillow counts from the pixel's edge
    corner = center - span / 2 + .5 - .5 * step
    crop = image.transform((width, height), Image.Transform.AFFINE,
                           (step[0], 0, corner[0], 0, step[1], corner[1]), Image.Resampling.BILINEAR)
    a, b = model(tensor(crop)).values()
    # Two rows of chances for every point, with two steps per pixel
    across, down = (a, b) if a.shape[-1] == 2 * width else (b, a)
    across, down = across[0], down[0]
    sure = np.minimum(across.max(axis=1), down.max(axis=1))
    points = np.stack((across.argmax(axis=1), down.argmax(axis=1)), 1) / 2 / size * span + center - span / 2
    found = np.empty((18, 3))
    for i, k in enumerate(JOINTS):
        if k is None:
            found[i] = *(points[5] + points[6]) / 2, min(sure[5], sure[6])
        else:
            found[i] = *points[k], sure[k]
    return found


def skeleton(size, persons):
    """The drawing vision.swift makes: colored bones and joints on black, for ControlNet OpenPose."""
    drawing = Image.new("RGB", size, "black")
    pen = ImageDraw.Draw(drawing)
    radius = max(2, max(size) / 128)

    def color(i, brightness):
        return tuple(round(255 * v) for v in colorsys.hsv_to_rgb(i / 18, 1, brightness))

    def dot(point, shade):
        pen.ellipse((point[0] - radius, point[1] - radius, point[0] + radius, point[1] + radius), fill=shade)

    bones = 0
    for person in persons:
        points = [(float(x), float(y)) if sure >= JOINT else None for x, y, sure in person]
        for i, (a, b) in enumerate(LINKS):
            if points[a] and points[b]:
                pen.line((points[a], points[b]), fill=color(i, .6), width=round(radius * 2))
                dot(points[a], color(i, .6))
                dot(points[b], color(i, .6))
                bones += 1
        for i, point in enumerate(points):
            if point:
                dot(point, color(i, 1))
    if not bones:
        raise NoSubject
    return drawing


def pose_map(image, find, estimate):
    image = flat(image)
    return skeleton(image.size, [joints(image, box, estimate) for box in people(image, find)])


# ---- depth ----------------------------------------------------------------------------------
DEPTH, DEPTH_LONG = 518, 1554


def depth_canvas(size):
    """The short side 518 pixels, both in steps of 14 (DPTImageProcessor with keep_aspect_ratio)."""
    scales = [DEPTH / v for v in size]
    scale = min(scales, key=lambda v: abs(1 - v))
    scale = min(scale, DEPTH_LONG / max(size))
    return tuple(max(14, round(v * scale / 14) * 14) for v in size)


def depth_map(image, model):
    """Near is white, far is black, as ControlNet Depth expects it."""
    image = flat(image)
    canvas = depth_canvas(image.size)
    near, = model(tensor(image.resize(canvas, Image.Resampling.BICUBIC))).values()
    near = near.reshape(near.shape[-2:])
    low, high = float(near.min()), float(near.max())
    shades = (near - low) / (high - low) * 255 if high - low > 1e-6 else np.zeros_like(near)
    result = Image.fromarray(np.rint(shades).astype(np.uint8))
    return result.resize(image.size, Image.Resampling.BICUBIC).convert("RGB")


# ---- faces ----------------------------------------------------------------------------------
FACE, FACE_SAME = .6, .3


def faces(image, model):
    """YuNet: boxes [x, y, width, height] as parts of the picture, from its top left corner."""
    image = flat(image)
    height, width = model.edges(640, 640)
    ratio = min(1, width / image.width, height / image.height)
    small = image.resize((max(1, round(image.width * ratio)), max(1, round(image.height * ratio))),
                         Image.Resampling.BILINEAR)
    canvas = Image.new("RGB", (width, height))
    canvas.paste(small)
    # Blue first, 0 to 255
    out = model(np.asarray(canvas, np.float32)[:, :, ::-1].transpose(2, 0, 1)[None])
    boxes, scores = [], []
    for stride in (8, 16, 32):
        kind, thing = (np.clip(out[f"{name}_{stride}"].reshape(-1), 0, 1) for name in ("cls", "obj"))
        score = np.sqrt(kind * thing)
        shape = out[f"bbox_{stride}"].reshape(-1, 4)
        y, x = np.mgrid[:height // stride, :width // stride]
        middle = (np.stack((x, y), -1).reshape(-1, 2) + shape[:, :2]) * stride
        half = np.exp(np.minimum(shape[:, 2:], 10)) * stride / 2
        keep = score >= FACE
        boxes.append(np.concatenate((middle - half, middle + half), axis=1)[keep])
        scores.append(score[keep])
    boxes, scores = np.concatenate(boxes), np.concatenate(scores)
    found = []
    for i in suppress(boxes, scores, FACE_SAME):
        x1, y1, x2, y2 = np.clip(boxes[i] / np.tile(small.size, 2), 0, 1).tolist()
        if x2 > x1 and y2 > y1:
            found.append([x1, y1, x2 - x1, y2 - y1])
    return found


# ---- process --------------------------------------------------------------------------------
def answer(kind, action, data, files, tell=lambda page: None):
    """The result of one request. `files`: the sessions, and for text the character list."""
    if kind == "ocr":
        def look(image):
            return recognize(image, *files)
        return (pdf_text(data, look, tell) if data.startswith(b"%PDF") else look(read_picture(data))).encode()
    image = read_picture(data)
    if kind == "cutout":
        number = 0 if action == "foreground" else int(action.removeprefix("subject"))
        profile = image.info.get("icc_profile")
        return png(cut_out(image, *files, number), **({"icc_profile": profile} if profile else {}))
    if kind == "pose":
        return png(pose_map(image, *files))
    if kind == "depth":
        return png(depth_map(image, *files))
    raise ValueError("unknown kind")


def load(kind, arguments):
    contents = [checked(path, digest) for path, digest in zip(arguments[::2], arguments[1::2], strict=True)]
    return [characters(content) if kind == "ocr" and path.endswith(".yml") else Model(session(content))
            for path, content in zip(arguments[::2], contents)]


def exactly(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise EOFError
    return data


def main():
    kind, *arguments = sys.argv[1:]
    files = load(kind, arguments)
    source, target = sys.stdin.buffer, sys.stdout.buffer
    if kind == "faces":
        while header := source.read(4):
            size, = struct.unpack("<I", header)
            if not 8 <= size <= 4 * 1024**2:
                raise ValueError
            target.write(json.dumps(faces(read_picture(exactly(source, size)), *files)).encode() + b"\n")
            target.flush()
        return

    def tell(page):
        target.write(json.dumps({"page": page}).encode() + b"\n")
        target.flush()

    while line := source.readline(1024):
        request = json.loads(line)
        if not 0 <= request["size"] <= REQUEST:
            raise ValueError
        data = exactly(source, request["size"])
        result = b""
        try:
            result = answer(kind, request["action"], data, files, tell)
            header = {"size": len(result)}
        except NoSubject:
            header = {"error": "subject"}
        except Unreadable:
            header = {"error": "unreadable"}
        except Exception as exc:  # noqa: BLE001 - the next picture can work again
            # Only the name: a message could quote the picture's text
            print(type(exc).__name__, file=sys.stderr, flush=True)
            header = {"error": "failed"}
        target.write(json.dumps(header).encode() + b"\n" + result)
        target.flush()


if __name__ == "__main__":
    main()
