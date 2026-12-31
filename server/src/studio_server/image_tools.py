"""Image tools without a model: PNG metadata, file names, templates, masks, blending back.

Everything here is plain Pillow or byte work and runs in a thread (never on the
event loop for large images). Measured and explained in the lab notes
(`labor-2026-12-16/LABOR.md` in the media folder):

- **Source image** (img2img, editing): width and height must
  match the output exactly, otherwise the image only becomes a reference.
  `fit_cover` therefore crops to the center and scales to exactly that size.
- **Reference image** (characters, photo as reference): it must have a *different*
  aspect ratio than the output, otherwise it becomes the canvas.
  `reference_crop` crops square, 3:4 for a square output.
- **Retouch**: transparency (alpha 0) in the input image acts like a fill mask at
  strength 1.0. Afterwards `blend_back` mixes the original back outside the mask:
  bit-identical from a few pixels outside, with the soft edge inside the mask.
- **PNG text**: prompt, seed, model and steps as iTXt chunks. Adding and removing
  works on the PNG chunks without re-encoding the image.
"""

from __future__ import annotations

import io
import math
import re
import struct
import unicodedata
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from . import i18n
from .i18n import msg

i18n.register({
    # Input images, masks and PNG data (texts for the UI)
    "bildwerk.not_png": {"en": "Not a PNG file.", "de": "Keine PNG-Datei."},
    "bildwerk.png_incomplete": {"en": "The PNG file is incomplete.", "de": "PNG-Datei ist unvollständig."},
    "bildwerk.unreadable": {"en": "not readable", "de": "nicht lesbar"},
    "bildwerk.file_empty": {"en": "The file is empty.", "de": "Die Datei ist leer."},
    "bildwerk.too_large": {
        "en": "The image is too large (at most 100 megapixels).",
        "de": "Das Bild ist zu groß (höchstens 100 Megapixel).",
    },
    "bildwerk.cannot_read_formats": {
        "en": "The image cannot be read. PNG, JPEG, WebP and HEIC are allowed.",
        "de": "Das Bild lässt sich nicht lesen. Erlaubt sind PNG, JPEG, WebP und HEIC.",
    },
    "bildwerk.format_not_allowed": {
        "en": "This image format does not work. PNG, JPEG, WebP and HEIC are allowed.",
        "de": "Dieses Bildformat geht nicht. Erlaubt sind PNG, JPEG, WebP und HEIC.",
    },
    "bildwerk.too_small": {
        "en": "The image is too small (at least 64 × 64 pixels).",
        "de": "Das Bild ist zu klein (mindestens 64 × 64 Pixel).",
    },
    "bildwerk.animated": {
        "en": "Animated pictures do not work here. Use a still picture or a video.",
        "de": "Animierte Bilder gehen hier nicht. Nimm ein Einzelbild oder ein Video.",
    },
    "bildwerk.cannot_read": {"en": "The image cannot be read.", "de": "Das Bild lässt sich nicht lesen."},
    "bildwerk.mask_png": {"en": "The mask must be a PNG.", "de": "Die Maske muss ein PNG sein."},
    "bildwerk.mask_too_large": {"en": "The mask is too large.", "de": "Die Maske ist zu groß."},
    "bildwerk.mask_unreadable": {"en": "The mask cannot be read.", "de": "Die Maske lässt sich nicht lesen."},
    "bildwerk.mask_empty": {
        "en": "The mask is empty. First mark the area that should change.",
        "de": "Die Maske ist leer. Markier zuerst die Stelle, die sich ändern soll.",
    },
    "bildwerk.size_changed": {
        "en": "The result has a different size than the original.",
        "de": "Das Ergebnis hat eine andere Größe als das Original.",
    },
})

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Chunks that carry text, time or EXIF: dropped for "without metadata"
METADATA_CHUNKS = {b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME"}
MAX_TEXT_BYTES = 1024 * 1024  # unpacked text of one chunk; the longest prompt is far below

# Retouch: the engine redraws whole blocks (up to 16 px beyond the mask), so the edge has to fade out inside it.
# Blurred twice by this radius and cut below MASK_CUT it reaches 2 px outside a straight edge and 6 px inside.
MASK_SOFT_PX = 3
MASK_CUT = 0.21
# New borders (outpainting): there is nothing of the original to fade to under the mask, so it fades outside
BORDER_DILATE_PX = 8
BORDER_BLUR_PX = 8
# Around the mask both pictures show the same thing: how far to look for a different brightness or colour, and up to
# which difference (levels of 255) it is still the same thing
RING_PX = 24
SAME_LEVELS = 60

# Photos as templates: largest side after reading, largest pixel count before decoding
PHOTO_MAX_SIDE = 4096
PHOTO_MAX_PIXELS = 100_000_000
# What the gallery and the own photos hold. A file from a restored backup may be anything under
# such a name; Pillow must not try its many other formats on it.
PICTURE_FORMATS = ("PNG", "JPEG", "WEBP")
PHOTO_FORMATS = {"PNG", "JPEG", "MPO", "WEBP", "HEIF", "HEIC"}


class BildwerkError(ValueError):
    """Input not usable (text for the interface)."""


# ---- PNG chunks --------------------------------------------------------------------
def png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    """Split a PNG into (type, content) chunks. Raises BildwerkError for broken data."""
    if not data.startswith(PNG_SIGNATURE):
        raise BildwerkError(msg("bildwerk.not_png"))
    out: list[tuple[bytes, bytes]] = []
    pos = len(PNG_SIGNATURE)
    n = len(data)
    while pos + 8 <= n:
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        start = pos + 8
        end = start + length
        if end + 4 > n:
            raise BildwerkError(msg("bildwerk.png_incomplete"))
        out.append((kind, data[start:end]))
        pos = end + 4  # skip the CRC (computed again when assembling)
        if kind == b"IEND":
            break
    if not out or out[0][0] != b"IHDR" or out[-1][0] != b"IEND":
        raise BildwerkError(msg("bildwerk.png_incomplete"))
    return out


def build_png(chunks: Iterable[tuple[bytes, bytes]]) -> bytes:
    parts = [PNG_SIGNATURE]
    for kind, body in chunks:
        parts.append(struct.pack(">I", len(body)))
        parts.append(kind)
        parts.append(body)
        parts.append(struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF))
    return b"".join(parts)


def _itxt(keyword: str, text: str) -> bytes:
    key = keyword.encode("latin-1", errors="replace")[:79]
    return key + b"\x00" + b"\x00\x00" + b"\x00" + b"\x00" + text.encode("utf-8")


def strip_png_metadata(data: bytes) -> bytes:
    """Remove all text, time and EXIF chunks (image data stays byte-identical)."""
    return build_png((k, b) for k, b in png_chunks(data) if k not in METADATA_CHUNKS)


def clean_png_from_image(data: bytes) -> bytes:
    """Any gallery image (JPEG, WebP) -> PNG without EXIF, XMP, ICC and text (rotated by EXIF)."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data), formats=PICTURE_FORMATS) as im:
            im.load()
            out = ImageOps.exif_transpose(im) or im.copy()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise BildwerkError(str(exc) or msg("bildwerk.unreadable")) from exc
    if out.mode not in ("RGB", "RGBA", "L", "LA"):
        out = out.convert("RGBA" if "A" in out.getbands() or "transparency" in out.info else "RGB")
    out.info = {}
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return strip_png_metadata(buf.getvalue())


def enhance_details(rgb, detail: int, denoise: int):
    """Edge-aware luminance adjustment with no RGB clipping or new local extrema."""
    import numpy as np
    from PIL import Image, ImageFilter

    if not (detail or denoise):
        return rgb
    lum = rgb.convert("L")
    y = np.asarray(lum, dtype=np.float32)
    smooth = np.asarray(lum.filter(ImageFilter.GaussianBlur(1.05)), dtype=np.float32)
    low = np.asarray(lum.filter(ImageFilter.MinFilter(3)), dtype=np.float32)
    high = np.asarray(lum.filter(ImageFilter.MaxFilter(3)), dtype=np.float32)
    # Smooth low-contrast textures only. Do not push noise or hard edges into halos.
    edge = np.clip((high - low - 8) / 32, 0, 1)
    delta = (y - smooth) * (edge * detail * 0.011 - (1 - edge) * denoise * 0.01)
    delta = np.clip(delta, np.maximum(low - y, -10), np.minimum(high - y, 10))
    pixels = np.asarray(rgb, dtype=np.int16)
    offset = np.clip(np.rint(delta), -pixels.min(axis=2), 255 - pixels.max(axis=2))
    return Image.fromarray((pixels + offset.astype(np.int16)[:, :, None]).astype(np.uint8))


def finish_details(path, tuning):
    from PIL import Image

    if not (tuning.get("detail") or tuning.get("denoise")):
        return
    with Image.open(path, formats=("PNG",)) as im:
        rgb = im.convert("RGB")
    enhanced = enhance_details(rgb, tuning.get("detail", 0), tuning.get("denoise", 0))
    enhanced.save(path, "PNG")


def add_png_text(data: bytes, items: dict[str, str]) -> bytes:
    """Replace existing text chunks and insert `items` as iTXt right after IHDR."""
    chunks = [(k, b) for k, b in png_chunks(data) if k not in METADATA_CHUNKS]
    texts = [(b"iTXt", _itxt(key, value)) for key, value in items.items() if value is not None and str(value) != ""]
    return build_png([chunks[0], *texts, *chunks[1:]])


def read_png_text(data: bytes) -> dict[str, str]:
    """Read tEXt and iTXt chunks (for tests and checks)."""
    out: dict[str, str] = {}
    for kind, body in png_chunks(data):
        if kind == b"tEXt":
            key, _, value = body.partition(b"\x00")
            out[key.decode("latin-1")] = value.decode("latin-1")
        elif kind == b"iTXt":
            key, _, rest = body.partition(b"\x00")
            flag = rest[0:1]
            rest = rest[2:]
            _lang, _, rest = rest.partition(b"\x00")
            _tkey, _, value = rest.partition(b"\x00")
            if flag == b"\x01":
                try:
                    value = zlib.decompressobj().decompress(value, MAX_TEXT_BYTES)
                except zlib.error:
                    continue
            out[key.decode("latin-1")] = value.decode("utf-8", errors="replace")
    return out


def metadata_items(meta: dict[str, Any]) -> dict[str, str]:
    """PNG text from an image's metadata: prompt, seed, model, steps (no paths)."""
    import json

    prompt = str(meta.get("prompt") or "")
    model = str(meta.get("model_name") or meta.get("model") or "")
    steps = meta.get("steps")
    seed = meta.get("seed")
    width, height = meta.get("width"), meta.get("height")
    params = [
        f"Steps: {steps}" if steps not in (None, "") else None,
        f"Sampler: {meta.get('sampler')}" if meta.get("sampler") else None,
        f"CFG scale: {meta.get('guidance_scale')}" if meta.get("guidance_scale") is not None else None,
        f"Seed: {seed}" if seed is not None else None,
        f"Size: {width}x{height}" if width and height else None,
        f"Model: {model}" if model else None,
        f"Strength: {meta.get('strength')}" if meta.get("strength") is not None else None,
    ]
    software = "Cloudfree Studio"
    if meta.get("engine_label"):
        software += f" · {meta['engine_label']}"
        if meta.get("engine_version"):
            software += f" {meta['engine_version']}"
    summary = {
        k: meta.get(k)
        for k in ("sheet", "preset", "art", "seed", "width", "height", "model_name", "steps", "strength",
                  "upscale", "created_at", "tuning")
        if meta.get(k) is not None
    }
    return {
        "Title": str(meta.get("sheet") or ""),
        "Description": prompt,
        "Software": software,
        "Source": model,
        "Creation Time": str(meta.get("created_at") or ""),
        "parameters": prompt + "\n" + ", ".join(p for p in params if p),
        "studio": json.dumps(summary, ensure_ascii=False, separators=(",", ":")),
    }


# ---- Descriptive file names --------------------------------------------------------
_STOPWORDS = {
    # English
    "a", "an", "the", "of", "in", "on", "at", "with", "and", "or", "to", "for", "from", "by", "is", "its",
    "photo", "image", "picture", "portrait", "close", "up", "very", "highly", "detailed",
    # German
    "ein", "eine", "einer", "eines", "einem", "einen", "der", "die", "das", "dem", "den", "des", "mit", "im",
    "und", "oder", "auf", "von", "vom", "zum", "zur", "am", "an", "bei", "fuer", "aus", "ist", "foto", "bild",
}


def fold(text: str) -> str:
    """Lower case without accents; ß -> ss, ä -> ae and so on (for search and file names)."""
    t = (text or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    t = unicodedata.normalize("NFKD", t)
    return "".join(c for c in t if not unicodedata.combining(c))


def search_text(text: str) -> str:
    """Search text in two spellings: "brücke" is found as brücke, bruecke and brucke."""
    plain = unicodedata.normalize("NFKD", (text or "").lower().replace("ß", "ss"))
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return fold(text) + " \n " + plain


def slug(text: str, words: int = 2, max_len: int = 32) -> str:
    parts = [w for w in re.findall(r"[a-z0-9]+", fold(text)) if w not in _STOPWORDS and len(w) > 1]
    out = "-".join(parts[:words])[:max_len].strip("-")
    return out or "bild"


def download_name(meta: dict[str, Any], suffix: str = ".png") -> str:
    """"B-0012_final_watchmaker-workshop.png": sheet, quality (or kind), two words of the prompt."""
    sheet = re.sub(r"[^A-Za-z0-9-]", "", str(meta.get("sheet") or "")) or "bild"
    art = meta.get("art")
    kind = {
        "bearbeiten": "bearbeitet",
        "retusche": "retusche",
        "hochskalieren": f"x{meta.get('upscale') or 2}",
    }.get(str(art), str(meta.get("preset") or "bild"))
    kind = re.sub(r"[^a-z0-9-]", "", kind) or "bild"
    return f"{sheet}_{kind}_{slug(str(meta.get('prompt') or ''))}{suffix}"


def download_bytes(meta: dict[str, Any], path: Path, details: bool = True) -> bytes:
    """The file of a picture to keep, or (without `details`) to pass on: a PNG without prompt, seed and model."""
    data = path.read_bytes()
    if path.suffix.lower() != ".png":
        # JPEG/WebP (older imports): lossless as PNG without EXIF, XMP and ICC
        return data if details else clean_png_from_image(data)
    if not details:
        return strip_png_metadata(data)
    return data if "Description" in read_png_text(data) else add_png_text(data, metadata_items(meta))


# ---- Read photos and masks ----------------------------------------------------------
_heif_registered = False


def _register_heif() -> None:
    global _heif_registered
    if _heif_registered:
        return
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except Exception:  # noqa: BLE001 - without pillow-heif there are simply no HEIC photos
        pass
    _heif_registered = True


def _photo_srgb(im):
    """Convert before stripping the source profile. Preserve alpha for compositing."""
    from PIL import ImageCms

    profile = im.info.get("icc_profile")
    if not isinstance(profile, bytes) or len(profile) > 4 * 1024**2:
        return im
    try:
        src = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        alpha = im.convert("RGBA").getchannel("A") if im.has_transparency_data else None
        colors = im if im.mode in ("CMYK", "L", "RGB") else im.convert("L" if im.mode == "LA" else "RGB")
        result = ImageCms.profileToProfile(colors, src, ImageCms.createProfile("sRGB"), outputMode="RGB")
        if alpha is not None:
            result.putalpha(alpha)
        return result
    except (OSError, ValueError, ImageCms.PyCMSError):
        return im


def flat_rgb(im):
    """A decoded picture as plain sRGB: profile converted, transparency on white, 16-bit gray scaled."""
    from PIL import Image

    if im.mode.startswith("I"):
        # convert() would clip every 16-bit value above 255 to white
        import numpy as np

        gray = Image.fromarray(np.clip(np.asarray(im, dtype=np.float64) / 257 + 0.5, 0, 255).astype(np.uint8))
        gray.info = {k: v for k, v in im.info.items() if k == "icc_profile"}
        im = gray
    im = _photo_srgb(im)
    if im.has_transparency_data:
        rgba = im.convert("RGBA")
        rgb = Image.new("RGB", rgba.size, (255, 255, 255))
        rgb.paste(rgba, mask=rgba.getchannel("A"))
    else:
        rgb = im.convert("RGB")
    rgb.info = {}  # no EXIF, no GPS, no ICC profile, no comments
    return rgb


def read_photo(source: bytes | Path, max_side: int, *, min_side: int = 1, still: bool = False):
    """Photo (PNG, JPEG, WebP, HEIC) -> sRGB image without metadata, rotated by EXIF, at most `max_side`.

    A JPEG may carry a second picture (MPO: HDR gain map, depth); the first one is the photo.
    `still`: refuse animated PNG and WebP instead of taking their first frame.
    """
    from PIL import Image, ImageOps, UnidentifiedImageError

    _register_heif()
    if not source:
        raise BildwerkError(msg("bildwerk.file_empty"))
    try:
        im = Image.open(io.BytesIO(source) if isinstance(source, bytes) else source)
    except Image.DecompressionBombError as exc:  # above ~179 MP: Pillow refuses already when opening
        raise BildwerkError(msg("bildwerk.too_large")) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise BildwerkError(msg("bildwerk.cannot_read_formats")) from exc
    with im:
        fmt = (im.format or "").upper()
        if fmt not in PHOTO_FORMATS:
            raise BildwerkError(msg("bildwerk.format_not_allowed"))
        w, h = im.size
        if min(w, h) < min_side:
            raise BildwerkError(msg("bildwerk.too_small"))
        if w * h > PHOTO_MAX_PIXELS:
            raise BildwerkError(msg("bildwerk.too_large"))
        if still and fmt in ("PNG", "WEBP") and getattr(im, "is_animated", False):
            raise BildwerkError(msg("bildwerk.animated"))
        try:
            if fmt in ("JPEG", "MPO"):
                # DCT scaling: decode large JPEGs already scaled down (saves memory)
                im.draft("RGB", (max_side, max_side))
            im.load()
            ImageOps.exif_transpose(im, in_place=True)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise BildwerkError(msg("bildwerk.cannot_read")) from exc
        rgb = flat_rgb(im)
    rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return rgb


def normalize_photo(data: bytes, max_side: int = PHOTO_MAX_SIDE, out_format: str = "PNG") -> tuple[bytes, int, int]:
    """Photo (PNG, JPEG, WebP, HEIC) -> PNG (or JPEG) without metadata (no EXIF, no GPS), rotated by EXIF.

    Largest side at most `max_side` (templates 4096, chat images for Qwen 1024). Transparency goes onto white.
    """
    rgb = read_photo(data, max_side, min_side=64)
    buf = io.BytesIO()
    if out_format == "JPEG":
        rgb.save(buf, "JPEG", quality=90, optimize=True)
    else:
        rgb.save(buf, "PNG", optimize=False)
    return buf.getvalue(), rgb.width, rgb.height


def normalize_mask(data: bytes) -> tuple[bytes, int, int, float]:
    """Painted mask (PNG) -> grayscale PNG, 255 = painted over. Also returns the share of the area.

    If the PNG has transparency, the alpha channel counts (painted brush strokes), else the brightness.
    """
    from PIL import Image, UnidentifiedImageError

    try:
        im = Image.open(io.BytesIO(data), formats=PICTURE_FORMATS)
        with im:
            if (im.format or "").upper() != "PNG":
                raise BildwerkError(msg("bildwerk.mask_png"))
            w, h = im.size
            if w * h > PHOTO_MAX_PIXELS:
                raise BildwerkError(msg("bildwerk.mask_too_large"))
            im.load()
            if "A" in im.getbands() or (im.mode == "P" and "transparency" in im.info):
                mask = im.convert("RGBA").getchannel("A")
            else:
                mask = im.convert("L")
    except Image.DecompressionBombError as exc:
        raise BildwerkError(msg("bildwerk.mask_too_large")) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise BildwerkError(msg("bildwerk.mask_unreadable")) from exc
    mask = mask.point(lambda v: 255 if v >= 128 else 0)
    hist = mask.histogram()
    share = hist[255] / max(1, w * h)
    buf = io.BytesIO()
    mask.save(buf, "PNG")
    return buf.getvalue(), w, h, share


# ---- Crop, mask, blend back ---------------------------------------------------------
def fit_cover(src: Path, width: int, height: int, dest: Path) -> None:
    """Crop to the center and scale to exactly width × height (source image, RGB PNG)."""
    from PIL import Image, ImageOps

    with Image.open(src, formats=PICTURE_FORMATS) as im:
        rgb = _opaque(im)
    if rgb.size != (width, height):
        rgb = ImageOps.fit(rgb, (width, height), Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    rgb.info = {}
    _save_png(rgb, dest)


def reference_size(width: int, height: int) -> tuple[int, int]:
    """Size of a reference: a different aspect ratio than the output (square, else 3:4)."""
    return (768, 1024) if width == height else (1024, 1024)


def reference_crop(src: Path, width: int, height: int, dest: Path) -> tuple[int, int]:
    """Crop a reference image: a section slightly above the center (faces), a different format than the output."""
    from PIL import Image, ImageOps

    size = reference_size(width, height)
    with Image.open(src, formats=PICTURE_FORMATS) as im:
        rgb = im.convert("RGB")
    rgb = ImageOps.fit(rgb, size, Image.Resampling.LANCZOS, centering=(0.5, 0.35))
    rgb.info = {}
    _save_png(rgb, dest)
    return size


def _opaque(im):
    """RGB on white. A plain conversion would bring back what was cut out: the colours are still there."""
    from PIL import Image

    if not im.has_transparency_data:
        return im.convert("RGB")
    rgba = im.convert("RGBA")
    paper = Image.new("RGB", im.size, "white")
    paper.paste(rgba, mask=rgba.getchannel("A"))
    return paper


# ---- Changing a picture whose size no model renders (cut to size, enlarged, from the image editor) ----
# The models are made for about one megapixel in steps of 64 (engine.SIZES)
WORK_PIXELS = 1216 * 896
WORK_STEP = 64
WORK_MAX_RATIO = 4
# Up to this many times WORK_PIXELS, a wholly changed picture keeps its own size. Beyond that
# it would only be blown up.
KEEP_SIZE_UP_TO = 1.5
# The part of a picture the engine sees around a marked area: at least this share of each side
WINDOW_MIN_SHARE = 0.5
WINDOW_MARGIN = 1.6


@dataclass(frozen=True)
class Refit:
    """How the result of a change goes back into the picture it came from."""

    output: tuple[int, int]
    # The part that was rendered (left, top, width, height), for a marked area
    window: tuple[int, int, int, int] | None = None


def working_size(width: int, height: int) -> tuple[int, int]:
    """The size in which a picture of this size is changed: same shape, about one megapixel."""
    ratio = min(WORK_MAX_RATIO, max(1 / WORK_MAX_RATIO, width / height))
    best = None
    for h in range(WORK_STEP * 8, WORK_STEP * 33, WORK_STEP):
        w = max(1, round(h * ratio / WORK_STEP)) * WORK_STEP
        share = w * h / WORK_PIXELS
        if 0.8 <= share <= 1.1:
            off = abs(math.log(w / h / ratio)) + 0.1 * abs(share - 1)
            if best is None or off < best[0]:
                best = (off, w, h)
    assert best is not None
    return best[1], best[2]


def needs_refit(src: Path, width: int, height: int) -> bool:
    from PIL import Image

    with Image.open(src, formats=PICTURE_FORMATS) as im:
        return im.size != (width, height) or im.has_transparency_data


def fit_for_change(src: Path, width: int, height: int, prep: Path, mask_png: Path | None = None) -> Refit:
    """Input for changing a picture of any size: `ausgang.png` in the size of the run, and what `refit` needs.

    With a mask only a window around it is rendered, so that a large picture keeps its sharpness;
    `original.png` and `maske.png` are this window in the picture's own resolution.
    """
    from PIL import Image

    with Image.open(src, formats=PICTURE_FORMATS) as im:
        rgb = _opaque(im)
    size = rgb.size
    if mask_png is None:
        _save_png(rgb.resize((width, height), Image.Resampling.LANCZOS), prep / "ausgang.png")
        large = size[0] * size[1] > KEEP_SIZE_UP_TO * WORK_PIXELS
        return Refit(output=_same_shape(size, width * height) if large else size)
    mask = _load_mask(mask_png, size)
    box = mask.getbbox()
    if box is None:
        raise BildwerkError(msg("bildwerk.mask_empty"))
    share = min(1.0, max(WINDOW_MIN_SHARE, width / size[0], WINDOW_MARGIN * (box[2] - box[0]) / size[0],
                         WINDOW_MARGIN * (box[3] - box[1]) / size[1]))
    w, h = max(1, round(size[0] * share)), max(1, round(size[1] * share))
    x = min(size[0] - w, max(0, (box[0] + box[2] - w) // 2))
    y = min(size[1] - h, max(0, (box[1] + box[3] - h) // 2))
    part = (x, y, x + w, y + h)
    _save_png(rgb.crop(part), prep / "original.png")
    _save_png(mask.crop(part), prep / "maske.png")
    _save_png(rgb.crop(part).resize((width, height), Image.Resampling.LANCZOS), prep / "ausschnitt.png")
    masked_canvas(prep / "ausschnitt.png", prep / "maske.png", prep / "ausgang.png")
    (prep / "quelle.png").write_bytes(src.read_bytes())
    return Refit(output=size, window=(x, y, w, h))


def refit(result: Path, prep: Path, back: Refit) -> None:
    """Bring the result of `fit_for_change` back to the picture: its size, and only the marked area in it."""
    from PIL import Image

    with Image.open(result, formats=("PNG",)) as im:
        new = im.convert("RGB")
    size = back.window[2:] if back.window else back.output
    if new.size != size:
        new = new.resize(size, Image.Resampling.LANCZOS)
    _save_png(new, result)
    if back.window is None:
        return
    blend_back(prep / "original.png", result, prep / "maske.png", result)
    with Image.open(result, formats=("PNG",)) as im:
        new = im.convert("RGB")
    with Image.open(prep / "quelle.png", formats=PICTURE_FORMATS) as im:
        clear = im.has_transparency_data
        out = im.convert("RGBA" if clear else "RGB")
    changed = None
    if clear:  # outside the marked area everything stays as clear as it was
        with Image.open(prep / "maske.png", formats=("PNG",)) as m:
            changed = _soft_edge(m.convert("L")).point(lambda v: 255 if v else 0)
    out.paste(new, back.window[:2], changed)
    out.info = {}
    _save_png(out, result)


def _same_shape(size: tuple[int, int], pixels: int) -> tuple[int, int]:
    scale = math.sqrt(pixels / (size[0] * size[1]))
    return max(1, round(size[0] * scale)), max(1, round(size[1] * scale))


def outpaint_canvas(src: Path, width: int, height: int, prep: Path) -> Refit | None:
    """Preserve the engine's supported resolution and reserve the outer eighth on each edge."""
    from PIL import Image

    dx, dy = width // 8, height // 8
    center = (dx, dy, width - dx, height - dy)
    with Image.open(src, formats=PICTURE_FORMATS) as source:
        small = _opaque(source).resize((width - 2 * dx, height - 2 * dy), Image.Resampling.LANCZOS)
    original = Image.new("RGB", (width, height))
    original.paste(small, center)
    mask = Image.new("L", (width, height), 255)
    mask.paste(0, center)
    _save_png(original, prep / "original.png")
    _save_png(mask, prep / "maske.png")
    return None if source.size == (width, height) else Refit(output=_same_shape(source.size, width * height))


def save_alpha(src: Path, dest: Path) -> None:
    """The opacity of a cut-out picture: an upscaler only knows colours."""
    from PIL import Image

    with Image.open(src, formats=PICTURE_FORMATS) as im:
        if im.has_transparency_data:
            _save_png(im.convert("RGBA").getchannel("A"), dest)


def put_alpha(result: Path, alpha_png: Path) -> None:
    from PIL import Image

    if not alpha_png.is_file():
        return
    with Image.open(result, formats=("PNG",)) as im, Image.open(alpha_png, formats=("PNG",)) as a:
        out = im.convert("RGB")
        out.putalpha(a.resize(out.size, Image.Resampling.LANCZOS))
    out.info = {}
    _save_png(out, result)


def masked_canvas(src: Path, mask_png: Path, dest: Path) -> None:
    """Source image with alpha 0 where it was painted over (for retouching at strength 1.0)."""
    from PIL import Image

    with Image.open(src, formats=PICTURE_FORMATS) as im:
        rgba = im.convert("RGBA")
    mask = _load_mask(mask_png, rgba.size)
    if mask.getbbox() is None:
        raise BildwerkError(msg("bildwerk.mask_empty"))
    alpha = mask.point(lambda v: 0 if v >= 128 else 255)
    rgba.putalpha(alpha)
    _save_png(rgba, dest)


def blend_back(original: Path, result: Path, mask_png: Path, dest: Path, *, empty_outside: bool = False) -> None:
    """Mix the original back outside the mask: the result only inside, brought to the brightness of its surroundings.

    `empty_outside` (outpainting): the original has nothing under the mask but black. The soft edge
    would mix that black into the new border, so the result fills it first.
    """
    from PIL import Image, ImageFilter

    with Image.open(original, formats=("PNG",)) as a:
        orig = a.convert("RGB")
    with Image.open(result, formats=("PNG",)) as b:
        new = b.convert("RGB")
    if new.size != orig.size:
        raise BildwerkError(msg("bildwerk.size_changed"))
    mask = _load_mask(mask_png, orig.size)
    new = _match_surroundings(orig, new, mask)
    if empty_outside:
        orig.paste(new, mask=mask)
        soft = mask.filter(ImageFilter.MaxFilter(2 * BORDER_DILATE_PX + 1)).filter(ImageFilter.GaussianBlur(BORDER_BLUR_PX))
    else:
        soft = _soft_edge(mask)
    out = Image.composite(new, orig, soft)
    out.info = {}
    _save_png(out, dest)


def _soft_edge(mask):
    """The mask with an edge that fades out inside it. Bounded: 2 * MASK_SOFT_PX outside there is nothing left."""
    import numpy as np
    from PIL import Image, ImageFilter

    blurred = mask.filter(ImageFilter.BoxBlur(MASK_SOFT_PX)).filter(ImageFilter.BoxBlur(MASK_SOFT_PX))
    # The middle of a thin stroke is not full after that, so it counts against the fullest spot nearby
    full = _widen(blurred, 4 * MASK_SOFT_PX)
    share = np.asarray(blurred, np.float32) / np.maximum(np.asarray(full, np.float32), 1)
    return Image.fromarray(np.rint(np.clip((share - MASK_CUT) / (1 - MASK_CUT), 0, 1) * 255).astype(np.uint8))


def _widen(mask, pixels: int):
    """In three steps, which is much faster than one large square."""
    from PIL import ImageFilter

    for _ in range(3):
        mask = mask.filter(ImageFilter.MaxFilter(2 * (pixels // 3) + 1))
    return mask


def _match_surroundings(orig, new, mask):
    """`new` with the brightness and colour of `orig`, measured where both show the same thing: around the mask."""
    import numpy as np
    from PIL import Image

    ring = (np.asarray(_widen(mask, RING_PX)) > 0) & (np.asarray(mask) == 0)
    pixels = np.asarray(new, np.int16)
    differences = np.asarray(orig, np.int16)[ring] - pixels[ring]
    same = np.abs(differences).max(axis=1, initial=0) <= SAME_LEVELS
    if not len(same) or same.mean() < 0.5:
        return new  # the engine drew something else there too: nothing to measure
    shift = np.rint(np.median(differences[same], axis=0)).astype(np.int16)
    if not shift.any():
        return new
    return Image.fromarray(np.clip(pixels + shift, 0, 255).astype(np.uint8))


def _load_mask(path: Path, size: tuple[int, int]):
    from PIL import Image

    with Image.open(path, formats=("PNG",)) as m:
        mask = m.convert("L")
    if mask.size != size:
        mask = mask.resize(size, Image.Resampling.BILINEAR)
    return mask.point(lambda v: 255 if v >= 128 else 0)


def _save_png(im, dest: Path) -> None:
    import os

    tmp = dest.with_name(f".{dest.name}.tmp")
    with open(tmp, "wb") as f:
        im.save(f, "PNG")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, dest)
