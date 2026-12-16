"""Bildwerkzeuge ohne Modell: PNG-Metadaten, Dateinamen, Vorlagen, Masken, Zurückmischen.

Alles hier ist reine Pillow- bzw. Byte-Arbeit und läuft im Thread (nie auf der
Ereignisschleife bei großen Bildern). Gemessen und begründet in
`medien/labor-2026-12-16/LABOR.md`:

- **Ausgangsbild** (img2img, Final als Verfeinerung, Bearbeiten): Breite und Höhe
  müssen exakt der Ausgabe entsprechen, sonst wird das Bild nur Referenz.
  `fit_cover` schneidet darum mittig zu und skaliert auf genau diese Größe.
- **Referenzbild** (Figuren, Foto als Referenz): Es muss ein *anderes*
  Seitenverhältnis als die Ausgabe haben, sonst wird es Arbeitsfläche.
  `reference_crop` schneidet quadratisch zu, bei quadratischer Ausgabe 3:4.
- **Retusche**: Transparenz (Alpha 0) im Eingabebild wirkt bei Stärke 1,0 wie
  eine Füllmaske. Danach mischt `blend_back` außerhalb der (um 8 px geweiteten,
  8 px weichgezeichneten) Maske das Original zurück: außen bitgleich.
- **PNG-Text**: Prompt, Seed, Modell und Schritte als iTXt-Blöcke. Hinzufügen und
  Entfernen arbeitet auf den PNG-Blöcken, ohne das Bild neu zu kodieren.
"""

from __future__ import annotations

import io
import re
import struct
import unicodedata
import zlib
from pathlib import Path
from typing import Any, Iterable

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Blöcke, die Text, Zeit oder EXIF tragen: fallen bei „ohne Metadaten“ weg
METADATA_CHUNKS = {b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME"}

# Retusche: so weit wird die Maske geweitet und weichgezeichnet (Labor f)
MASK_DILATE_PX = 8
MASK_BLUR_PX = 8

# Fotos als Vorlage: größte Kante nach dem Einlesen, größte Pixelzahl vor dem Dekodieren
PHOTO_MAX_SIDE = 4096
PHOTO_MAX_PIXELS = 100_000_000
PHOTO_FORMATS = {"PNG", "JPEG", "MPO", "WEBP", "HEIF", "HEIC"}


class BildwerkError(ValueError):
    """Eingabe nicht brauchbar (Text für die Oberfläche)."""


# ---- PNG-Blöcke ------------------------------------------------------------------
def png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    """PNG in (Typ, Inhalt)-Blöcke zerlegen. Wirft BildwerkError bei kaputten Daten."""
    if not data.startswith(PNG_SIGNATURE):
        raise BildwerkError("Keine PNG-Datei.")
    out: list[tuple[bytes, bytes]] = []
    pos = len(PNG_SIGNATURE)
    n = len(data)
    while pos + 8 <= n:
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        start = pos + 8
        end = start + length
        if end + 4 > n:
            raise BildwerkError("PNG-Datei ist unvollständig.")
        out.append((kind, data[start:end]))
        pos = end + 4  # CRC überspringen (wird beim Zusammensetzen neu gerechnet)
        if kind == b"IEND":
            break
    if not out or out[0][0] != b"IHDR" or out[-1][0] != b"IEND":
        raise BildwerkError("PNG-Datei ist unvollständig.")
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
    """Alle Text-, Zeit- und EXIF-Blöcke entfernen (Bilddaten bleiben byte-gleich)."""
    return build_png((k, b) for k, b in png_chunks(data) if k not in METADATA_CHUNKS)


def clean_png_from_image(data: bytes) -> bytes:
    """Beliebiges Galeriebild (JPEG, WebP) -> PNG ohne EXIF, XMP, ICC und Text (gedreht nach EXIF)."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            out = ImageOps.exif_transpose(im) or im.copy()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise BildwerkError(str(exc) or "nicht lesbar") from exc
    if out.mode not in ("RGB", "RGBA", "L", "LA"):
        out = out.convert("RGBA" if "A" in out.getbands() or "transparency" in out.info else "RGB")
    out.info = {}
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return strip_png_metadata(buf.getvalue())


def add_png_text(data: bytes, items: dict[str, str]) -> bytes:
    """Vorhandene Text-Blöcke ersetzen und `items` als iTXt direkt nach IHDR einfügen."""
    chunks = [(k, b) for k, b in png_chunks(data) if k not in METADATA_CHUNKS]
    texts = [(b"iTXt", _itxt(key, value)) for key, value in items.items() if value is not None and str(value) != ""]
    return build_png([chunks[0], *texts, *chunks[1:]])


def read_png_text(data: bytes) -> dict[str, str]:
    """tEXt- und iTXt-Blöcke lesen (für Tests und Prüfungen)."""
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
                value = zlib.decompress(value)
            out[key.decode("latin-1")] = value.decode("utf-8", errors="replace")
    return out


def metadata_items(meta: dict[str, Any]) -> dict[str, str]:
    """PNG-Text aus den Metadaten eines Bildes: Prompt, Seed, Modell, Schritte (keine Pfade)."""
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
                  "upscale", "created_at")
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


# ---- Sprechende Dateinamen ---------------------------------------------------------
_STOPWORDS = {
    # englisch
    "a", "an", "the", "of", "in", "on", "at", "with", "and", "or", "to", "for", "from", "by", "is", "its",
    "photo", "image", "picture", "portrait", "close", "up", "very", "highly", "detailed",
    # deutsch
    "ein", "eine", "einer", "eines", "einem", "einen", "der", "die", "das", "dem", "den", "des", "mit", "im",
    "und", "oder", "auf", "von", "vom", "zum", "zur", "am", "an", "bei", "fuer", "aus", "ist", "foto", "bild",
}


def fold(text: str) -> str:
    """Kleinschreibung ohne Akzente; ß -> ss, ä -> ae usw. (für Suche und Dateinamen)."""
    t = (text or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    t = unicodedata.normalize("NFKD", t)
    return "".join(c for c in t if not unicodedata.combining(c))


def search_text(text: str) -> str:
    """Suchtext in zwei Schreibweisen: „brücke“ findet man als brücke, bruecke und brucke."""
    plain = unicodedata.normalize("NFKD", (text or "").lower().replace("ß", "ss"))
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return fold(text) + " \n " + plain


def slug(text: str, words: int = 2, max_len: int = 32) -> str:
    parts = [w for w in re.findall(r"[a-z0-9]+", fold(text)) if w not in _STOPWORDS and len(w) > 1]
    out = "-".join(parts[:words])[:max_len].strip("-")
    return out or "bild"


def download_name(meta: dict[str, Any], suffix: str = ".png") -> str:
    """„B-0012_final_uhrmacher-werkstatt.png“: Blatt, Qualität (bzw. Art), zwei Wörter des Prompts."""
    sheet = re.sub(r"[^A-Za-z0-9-]", "", str(meta.get("sheet") or "")) or "bild"
    art = meta.get("art")
    kind = {
        "bearbeiten": "bearbeitet",
        "retusche": "retusche",
        "hochskalieren": f"x{meta.get('upscale') or 2}",
    }.get(str(art), str(meta.get("preset") or "bild"))
    kind = re.sub(r"[^a-z0-9-]", "", kind) or "bild"
    return f"{sheet}_{kind}_{slug(str(meta.get('prompt') or ''))}{suffix}"


# ---- Fotos und Masken einlesen -------------------------------------------------------
_heif_registered = False


def _register_heif() -> None:
    global _heif_registered
    if _heif_registered:
        return
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except Exception:  # noqa: BLE001 - ohne pillow-heif gehen eben keine HEIC-Fotos
        pass
    _heif_registered = True


def normalize_photo(data: bytes, max_side: int = PHOTO_MAX_SIDE, out_format: str = "PNG") -> tuple[bytes, int, int]:
    """Foto (PNG, JPEG, WebP, HEIC) -> PNG (oder JPEG) ohne Metadaten (kein EXIF, kein GPS), gedreht nach EXIF.

    Größte Kante höchstens `max_side` (Vorlagen 4096, Chat-Bilder für Qwen 1024). Transparenz wird auf Weiß gelegt.
    """
    from PIL import Image, ImageOps, UnidentifiedImageError

    _register_heif()
    if not data:
        raise BildwerkError("Die Datei ist leer.")
    try:
        im = Image.open(io.BytesIO(data))
    except Image.DecompressionBombError as exc:  # über ~179 MP: Pillow lehnt schon beim Öffnen ab
        raise BildwerkError("Das Bild ist zu groß (höchstens 100 Megapixel).") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise BildwerkError("Das Bild lässt sich nicht lesen. Erlaubt sind PNG, JPEG, WebP und HEIC.") from exc
    with im:
        fmt = (im.format or "").upper()
        if fmt not in PHOTO_FORMATS:
            raise BildwerkError("Dieses Bildformat geht nicht. Erlaubt sind PNG, JPEG, WebP und HEIC.")
        w, h = im.size
        if w < 64 or h < 64:
            raise BildwerkError("Das Bild ist zu klein (mindestens 64 × 64 Pixel).")
        if w * h > PHOTO_MAX_PIXELS:
            raise BildwerkError("Das Bild ist zu groß (höchstens 100 Megapixel).")
        try:
            if fmt in ("JPEG", "MPO"):
                # DCT-Skalierung: große JPEGs gleich verkleinert dekodieren (spart Arbeitsspeicher)
                im.draft("RGB", (max_side, max_side))
            im.load()
            ImageOps.exif_transpose(im, in_place=True)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise BildwerkError("Das Bild lässt sich nicht lesen.") from exc
        if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            rgb = Image.new("RGB", rgba.size, (255, 255, 255))
            rgb.paste(rgba, mask=rgba.getchannel("A"))
        else:
            rgb = im.convert("RGB")
    rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    rgb.info = {}  # kein EXIF, kein GPS, kein ICC-Profil, keine Kommentare
    buf = io.BytesIO()
    if out_format == "JPEG":
        rgb.save(buf, "JPEG", quality=90, optimize=True)
    else:
        rgb.save(buf, "PNG", optimize=False)
    return buf.getvalue(), rgb.width, rgb.height


def normalize_mask(data: bytes) -> tuple[bytes, int, int, float]:
    """Gemalte Maske (PNG) -> Graustufen-PNG, 255 = übermalt. Liefert auch den Anteil der Fläche.

    Hat das PNG Transparenz, zählt der Alphakanal (gemalte Pinselstriche), sonst die Helligkeit.
    """
    from PIL import Image, UnidentifiedImageError

    try:
        im = Image.open(io.BytesIO(data))
        with im:
            if (im.format or "").upper() != "PNG":
                raise BildwerkError("Die Maske muss ein PNG sein.")
            w, h = im.size
            if w * h > PHOTO_MAX_PIXELS:
                raise BildwerkError("Die Maske ist zu groß.")
            im.load()
            if "A" in im.getbands() or (im.mode == "P" and "transparency" in im.info):
                mask = im.convert("RGBA").getchannel("A")
            else:
                mask = im.convert("L")
    except Image.DecompressionBombError as exc:
        raise BildwerkError("Die Maske ist zu groß.") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise BildwerkError("Die Maske lässt sich nicht lesen.") from exc
    mask = mask.point(lambda v: 255 if v >= 128 else 0)
    hist = mask.histogram()
    share = hist[255] / max(1, w * h)
    buf = io.BytesIO()
    mask.save(buf, "PNG")
    return buf.getvalue(), w, h, share


# ---- Zuschneiden, Maskieren, Zurückmischen --------------------------------------------
def fit_cover(src: Path, width: int, height: int, dest: Path) -> None:
    """Mittig zuschneiden und exakt auf width × height skalieren (Ausgangsbild, RGB-PNG)."""
    from PIL import Image, ImageOps

    with Image.open(src) as im:
        rgb = im.convert("RGB")
    if rgb.size != (width, height):
        rgb = ImageOps.fit(rgb, (width, height), Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    rgb.info = {}
    _save_png(rgb, dest)


def reference_size(width: int, height: int) -> tuple[int, int]:
    """Größe einer Referenz: anderes Seitenverhältnis als die Ausgabe (quadratisch, sonst 3:4)."""
    return (768, 1024) if width == height else (1024, 1024)


def reference_crop(src: Path, width: int, height: int, dest: Path) -> tuple[int, int]:
    """Referenzbild zuschneiden: Ausschnitt etwas über der Mitte (Gesichter), anderes Format als die Ausgabe."""
    from PIL import Image, ImageOps

    size = reference_size(width, height)
    with Image.open(src) as im:
        rgb = im.convert("RGB")
    rgb = ImageOps.fit(rgb, size, Image.Resampling.LANCZOS, centering=(0.5, 0.35))
    rgb.info = {}
    _save_png(rgb, dest)
    return size


def masked_canvas(src: Path, mask_png: Path, dest: Path) -> None:
    """Ausgangsbild mit Alpha 0 an den übermalten Stellen (für Retusche mit Stärke 1,0)."""
    from PIL import Image

    with Image.open(src) as im:
        rgba = im.convert("RGBA")
    mask = _load_mask(mask_png, rgba.size)
    if mask.getbbox() is None:
        raise BildwerkError("Die Maske ist leer. Markier zuerst die Stelle, die sich ändern soll.")
    alpha = mask.point(lambda v: 0 if v >= 128 else 255)
    rgba.putalpha(alpha)
    _save_png(rgba, dest)


def blend_back(original: Path, result: Path, mask_png: Path, dest: Path,
               dilate: int = MASK_DILATE_PX, blur: int = MASK_BLUR_PX) -> None:
    """Außerhalb der Maske das Original zurückmischen: Ergebnis nur in der (weichen) Maske."""
    from PIL import Image, ImageFilter

    with Image.open(original) as a:
        orig = a.convert("RGB")
    with Image.open(result) as b:
        new = b.convert("RGB")
    if new.size != orig.size:
        raise BildwerkError("Das Ergebnis hat eine andere Größe als das Original.")
    mask = _load_mask(mask_png, orig.size)
    if dilate > 0:
        mask = mask.filter(ImageFilter.MaxFilter(2 * dilate + 1))
    if blur > 0:
        mask = mask.filter(ImageFilter.GaussianBlur(blur))
    out = Image.composite(new, orig, mask)
    out.info = {}
    _save_png(out, dest)


def _load_mask(path: Path, size: tuple[int, int]):
    from PIL import Image

    with Image.open(path) as m:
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
