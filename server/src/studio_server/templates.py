"""Own photos as templates, painted masks and characters (data/templates, data/characters.json;
legacy: daten/vorlagen, daten/figuren.json).

- **Templates** (`Vorlagen`) are uploaded photos (source image with strength, or reference)
  and painted masks for retouching. Only a cleaned PNG copy is stored: rotated by EXIF,
  without EXIF, GPS, ICC profile and comments, longest edge 4096 px
  (`bildwerk.normalize_photo`). HEIC works through pillow-heif.
- Folders 0700, files 0600. `prune` removes templates no longer needed (older than 24 h,
  used by no waiting job and no character): the original stays on the Mac it came from.
- **Characters** (`Figuren`, "@Mia") have a name, a fixed description and optionally a
  reference photo (a template). In the prompt "@Mia" is replaced by "Mia (description)", the
  photo goes along as a reference image (`bildwerk.reference_crop`).

Error texts come from the catalog (`vorlagen.*`).
"""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from . import image_tools, i18n
from .i18n import msg
from .storage import filled, fitting, now_iso, read_json, write_json

i18n.register({
    "vorlagen.unknown_purpose": {
        "en": "Unknown purpose. Allowed: foto, maske.",
        "de": "Unbekannter Zweck. Erlaubt: foto, maske.",
    },
    "vorlagen.too_big": {"en": "The file is too large (at most {mb} MB).", "de": "Die Datei ist zu groß (höchstens {mb} MB)."},
    "vorlagen.bad_name": {
        "en": "The name needs 1–32 characters: letters, digits, - or _, without spaces.",
        "de": "Der Name braucht 1–32 Zeichen: Buchstaben, Ziffern, - oder _, ohne Leerzeichen.",
    },
    "vorlagen.name_exists": {"en": "A character “{name}” already exists.", "de": "Eine Figur „{name}“ gibt es schon."},
    "vorlagen.photo_gone": {
        "en": "The reference photo no longer exists. Please upload it again.",
        "de": "Das Referenzfoto gibt es nicht (mehr). Bitte neu hochladen.",
    },
    "vorlagen.bad_seed": {
        "en": "The start number is a whole number from 0 to 4294967295.",
        "de": "Die Startzahl ist eine ganze Zahl von 0 bis 4294967295.",
    },
    "vorlagen.bad_fixed_seed": {"en": "“fester_seed” needs true or false.", "de": "„fester_seed“ braucht true oder false."},
    "vorlagen.too_many": {"en": "At most {max} characters.", "de": "Höchstens {max} Figuren."},
    "vorlagen.needs_name": {"en": "The character needs a name.", "de": "Die Figur braucht einen Namen."},
    "vorlagen.too_many_per_image": {
        "en": "At most {max} characters per image.",
        "de": "Höchstens {max} Figuren pro Bild.",
    },
})

VORLAGE_PREFIX = "v-"
ID_RE = re.compile(r"^v-[0-9a-f]{16}$")
FIGUR_ID_RE = re.compile(r"^f-[0-9a-f]{12}$")
# upload limit for photos (an iPhone HEIC has 2–5 MB, a PNG from the camera app up to ~25 MB)
MAX_PHOTO_BYTES = 40 * 1024 * 1024
MAX_MASK_BYTES = 8 * 1024 * 1024
PRUNE_AGE_SECONDS = 24 * 3600
ZWECKE = ("foto", "maske")
_DECODE_SLOT = threading.Semaphore(1)

FIGUR_NAME_RE = re.compile(r"^[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9_-]{0,31}$")
MENTION_RE = re.compile(r"@([A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9_-]{0,31})")
MAX_FIGUREN = 50
MAX_FIGUREN_JE_BILD = 2


class VorlageError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _short_name(name: str) -> str:
    base = os.path.basename(name or "").strip() or "Foto"
    return base[:80]


class VorlagenStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass

    def path(self, vorlage_id: str) -> Path | None:
        if not ID_RE.match(vorlage_id or ""):
            return None
        p = self.root / f"{vorlage_id}.png"
        return p if p.is_file() else None

    def get(self, vorlage_id: str) -> dict[str, Any] | None:
        if not ID_RE.match(vorlage_id or ""):
            return None
        meta = read_json(self.root / f"{vorlage_id}.json")
        if not isinstance(meta, dict) or self.path(vorlage_id) is None:
            return None
        return meta

    def save(self, data: bytes, name: str, zweck: str = "foto") -> dict[str, Any]:
        """Check, clean and store a photo or mask. Raises VorlageError (413/415/422)."""
        if zweck not in ZWECKE:
            raise VorlageError(422, msg("vorlagen.unknown_purpose"))
        limit = MAX_PHOTO_BYTES if zweck == "foto" else MAX_MASK_BYTES
        if len(data) > limit:
            raise VorlageError(413, msg("vorlagen.too_big", mb=limit // (1024 * 1024)))
        try:
            # decode at most one photo at a time (up to 100 MP, next to Qwen or a render)
            with _DECODE_SLOT:
                if zweck == "foto":
                    png, w, h = image_tools.normalize_photo(data)
                    share = None
                else:
                    png, w, h, share = image_tools.normalize_mask(data)
        except image_tools.BildwerkError as exc:
            raise VorlageError(422, str(exc)) from exc
        self._ensure()
        vorlage_id = VORLAGE_PREFIX + secrets.token_hex(8)
        target = self.root / f"{vorlage_id}.png"
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(png)
            f.flush()
            os.fsync(f.fileno())
        meta = {
            "id": vorlage_id,
            "zweck": zweck,
            "name": _short_name(name),
            "width": w,
            "height": h,
            "bytes": len(png),
            "created_at": now_iso(),
        }
        if share is not None:
            meta["anteil"] = round(share, 4)
        write_json(self.root / f"{vorlage_id}.json", meta, mode=0o600)
        return meta

    def delete(self, vorlage_id: str) -> bool:
        if not ID_RE.match(vorlage_id or ""):
            return False
        found = False
        for suffix in (".png", ".json"):
            p = self.root / f"{vorlage_id}{suffix}"
            try:
                p.unlink()
                found = True
            except FileNotFoundError:
                pass
        return found

    def prune(self, keep: Iterable[str], now: float | None = None, max_age: float = PRUNE_AGE_SECONDS) -> int:
        """Remove templates older than `max_age` that nothing needs any more."""
        keep_set = set(keep)
        now = time.time() if now is None else now
        removed = 0
        try:
            entries = list(self.root.glob("v-*.png"))
        except OSError:
            return 0
        for png in entries:
            vid = png.stem
            if vid in keep_set or not ID_RE.match(vid):
                continue
            try:
                age = now - png.stat().st_mtime
            except OSError:
                continue
            if age >= max_age and self.delete(vid):
                removed += 1
        return removed


def public_vorlage(meta: dict[str, Any]) -> dict[str, Any]:
    out = {k: meta.get(k) for k in ("id", "zweck", "name", "width", "height", "bytes", "created_at", "anteil")}
    out["url"] = f"/api/vorlagen/{meta['id']}/bild"
    return out


# ---- Characters -----------------------------------------------------------------
_FIGUR = {**dict.fromkeys(("id", "name", "beschreibung", "vorlage_id", "created_at", "updated_at"), str), "fester_seed": bool}


class FigurenStore:
    """characters file: [{id, name, beschreibung, vorlage_id, seed, fester_seed, created_at, updated_at}].

    Consistent characters: the description goes into the prompt, the reference photo along
    as another image (lab e: it works, but not as an exact identity), and every character
    has a fixed seed. With `fester_seed` on (default), every image with the character renders
    with this seed unless you give a seed of your own. Without a photo that is the fallback
    "same text plus same seed". Older characters get their seed when first read.
    """

    def __init__(self, path: Path, vorlagen: VorlagenStore) -> None:
        self.path = path
        self.vorlagen = vorlagen

    def list(self) -> list[dict[str, Any]]:
        items = [filled(f, {"name": "?"}) for f in fitting(read_json(self.path), [_FIGUR]) or [] if FIGUR_ID_RE.match(f.get("id") or "")]
        missing = [f for f in items if not _valid_seed(f.get("seed"))]
        if missing:
            # characters from before the fixed seed: roll once and keep it
            for f in missing:
                f["seed"] = secrets.randbelow(2**32)
                f.setdefault("fester_seed", True)
            try:
                self._write(items)
            except OSError:
                pass
        return items

    def _write(self, items: list[dict[str, Any]]) -> None:
        write_json(self.path, items, mode=0o600)

    def get(self, figur_id: str) -> dict[str, Any] | None:
        return next((f for f in self.list() if f["id"] == figur_id), None)

    def by_name(self, name: str) -> dict[str, Any] | None:
        key = name.casefold()
        return next((f for f in self.list() if str(f.get("name", "")).casefold() == key), None)

    def _check(self, data: dict[str, Any], current_id: str | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "name" in data:
            name = str(data["name"] or "").strip().lstrip("@")
            if not FIGUR_NAME_RE.match(name):
                raise VorlageError(422, msg("vorlagen.bad_name"))
            other = self.by_name(name)
            if other is not None and other["id"] != current_id:
                raise VorlageError(409, msg("vorlagen.name_exists", name=name))
            out["name"] = name
        if "beschreibung" in data:
            out["beschreibung"] = re.sub(r"\s+", " ", str(data["beschreibung"] or "")).strip()[:600]
        if "vorlage_id" in data:
            vid = data["vorlage_id"]
            if vid:
                meta = self.vorlagen.get(str(vid))
                if meta is None or meta.get("zweck") != "foto":
                    raise VorlageError(422, msg("vorlagen.photo_gone"))
            out["vorlage_id"] = vid or None
        if "seed" in data and data["seed"] is not None:
            if not _valid_seed(data["seed"]):
                raise VorlageError(422, msg("vorlagen.bad_seed"))
            out["seed"] = int(data["seed"])
        if "fester_seed" in data and data["fester_seed"] is not None:
            if not isinstance(data["fester_seed"], bool):
                raise VorlageError(422, msg("vorlagen.bad_fixed_seed"))
            out["fester_seed"] = data["fester_seed"]
        return out

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        items = self.list()
        if len(items) >= MAX_FIGUREN:
            raise VorlageError(409, msg("vorlagen.too_many", max=MAX_FIGUREN))
        fields = self._check({"beschreibung": "", "vorlage_id": None, "fester_seed": True, **data})
        if "name" not in fields:
            raise VorlageError(422, msg("vorlagen.needs_name"))
        fields.setdefault("seed", secrets.randbelow(2**32))
        figur = {"id": "f-" + secrets.token_hex(6), **fields, "created_at": now_iso(), "updated_at": now_iso()}
        items.append(figur)
        self._write(items)
        return figur

    def update(self, figur_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
        items = self.list()
        for f in items:
            if f["id"] == figur_id:
                f.update(self._check(data, current_id=figur_id))
                f["updated_at"] = now_iso()
                self._write(items)
                return f
        return None

    def delete(self, figur_id: str) -> bool:
        items = self.list()
        rest = [f for f in items if f["id"] != figur_id]
        if len(rest) == len(items):
            return False
        self._write(rest)
        return True

    def vorlage_ids(self) -> set[str]:
        return {str(f["vorlage_id"]) for f in self.list() if f.get("vorlage_id")}

    def resolve(self, prompt: str) -> tuple[str, list[dict[str, Any]]]:
        """Replace "@Mia" in the prompt by "Mia (description)"; returns the characters found.

        Unknown @ names stay. More than MAX_FIGUREN_JE_BILD characters -> VorlageError.
        """
        found: list[dict[str, Any]] = []

        def repl(m: re.Match) -> str:
            figur = self.by_name(m.group(1))
            if figur is None:
                return m.group(0)
            if all(f["id"] != figur["id"] for f in found):
                found.append(figur)
            desc = str(figur.get("beschreibung") or "").strip()
            return f"{figur['name']} ({desc})" if desc else str(figur["name"])

        text = MENTION_RE.sub(repl, prompt)
        if len(found) > MAX_FIGUREN_JE_BILD:
            raise VorlageError(422, msg("vorlagen.too_many_per_image", max=MAX_FIGUREN_JE_BILD))
        return text, found


def public_figur(f: dict[str, Any]) -> dict[str, Any]:
    out = {k: f.get(k) for k in ("id", "name", "beschreibung", "vorlage_id", "seed", "created_at", "updated_at")}
    out["fester_seed"] = f.get("fester_seed", True) is not False
    out["bild_url"] = f"/api/vorlagen/{f['vorlage_id']}/bild" if f.get("vorlage_id") else None
    return out


def _valid_seed(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2**32 - 1
