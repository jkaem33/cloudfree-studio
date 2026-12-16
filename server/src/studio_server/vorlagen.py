"""Eigene Fotos als Vorlage, gemalte Masken und Figuren (daten/vorlagen, daten/figuren.json).

- **Vorlagen** sind hochgeladene Fotos (Ausgangsbild mit Stärke oder Referenz) und
  gemalte Masken für die Retusche. Gespeichert wird nur eine bereinigte PNG-Kopie:
  nach EXIF gedreht, ohne EXIF, GPS, ICC-Profil und Kommentare, größte Kante
  4096 px (`bildwerk.normalize_photo`). HEIC geht über pillow-heif.
- Ordner 0700, Dateien 0600. Nicht mehr gebrauchte Vorlagen (älter als 24 h, von
  keinem wartenden Auftrag und keiner Figur benutzt) räumt `prune` weg: Das
  Original bleibt ja auf dem Mac, wo es herkam.
- **Figuren** („@Mia“) haben einen Namen, eine feste Beschreibung und optional ein
  Referenzfoto (eine Vorlage). Im Prompt wird „@Mia“ durch „Mia (Beschreibung)“
  ersetzt, das Foto geht als Referenzbild mit (`bildwerk.reference_crop`).
"""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from . import bildwerk
from .storage import now_iso, read_json, write_json

VORLAGE_PREFIX = "v-"
ID_RE = re.compile(r"^v-[0-9a-f]{16}$")
FIGUR_ID_RE = re.compile(r"^f-[0-9a-f]{12}$")
# Upload-Grenze für Fotos (ein HEIC vom iPhone hat 2–5 MB, ein PNG aus der Kamera-App bis ~25 MB)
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
        """Foto oder Maske prüfen, bereinigen und ablegen. Wirft VorlageError (413/415/422)."""
        if zweck not in ZWECKE:
            raise VorlageError(422, "Unbekannter Zweck. Erlaubt: foto, maske.")
        limit = MAX_PHOTO_BYTES if zweck == "foto" else MAX_MASK_BYTES
        if len(data) > limit:
            raise VorlageError(413, f"Die Datei ist zu groß (höchstens {limit // (1024 * 1024)} MB).")
        try:
            # Höchstens ein Foto gleichzeitig dekodieren (bis 100 MP, neben Qwen oder einem Render)
            with _DECODE_SLOT:
                if zweck == "foto":
                    png, w, h = bildwerk.normalize_photo(data)
                    share = None
                else:
                    png, w, h, share = bildwerk.normalize_mask(data)
        except bildwerk.BildwerkError as exc:
            raise VorlageError(422, str(exc)) from exc
        self._ensure()
        vorlage_id = VORLAGE_PREFIX + secrets.token_hex(8)
        target = self.root / f"{vorlage_id}.png"
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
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
        """Vorlagen entfernen, die älter als `max_age` sind und nichts mehr braucht."""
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


# ---- Figuren --------------------------------------------------------------------
class FigurenStore:
    """daten/figuren.json: [{id, name, beschreibung, vorlage_id, seed, fester_seed, created_at, updated_at}].

    Konsistente Figuren: Die Beschreibung geht in den Prompt, das Referenzfoto als weiteres
    Bild mit (Labor e: wirkt, aber nicht als exakte Identität), und jede Figur hat einen
    festen Seed. Ist `fester_seed` an (Standard), rechnet jedes Bild mit der Figur mit diesem
    Seed, solange du keinen eigenen Seed angibst. Ohne Foto ist das die Notlösung „gleicher
    Text plus gleicher Seed“. Ältere Figuren bekommen ihren Seed beim ersten Lesen.
    """

    def __init__(self, path: Path, vorlagen: VorlagenStore) -> None:
        self.path = path
        self.vorlagen = vorlagen

    def list(self) -> list[dict[str, Any]]:
        raw = read_json(self.path, [])
        if not isinstance(raw, list):
            return []
        items = [f for f in raw if isinstance(f, dict) and FIGUR_ID_RE.match(str(f.get("id") or ""))]
        missing = [f for f in items if not _valid_seed(f.get("seed"))]
        if missing:
            # Figuren von vor dem festen Seed: einmal würfeln und festhalten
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
                raise VorlageError(422, "Der Name braucht 1–32 Zeichen: Buchstaben, Ziffern, - oder _, ohne Leerzeichen.")
            other = self.by_name(name)
            if other is not None and other["id"] != current_id:
                raise VorlageError(409, f"Eine Figur „{name}“ gibt es schon.")
            out["name"] = name
        if "beschreibung" in data:
            out["beschreibung"] = re.sub(r"\s+", " ", str(data["beschreibung"] or "")).strip()[:600]
        if "vorlage_id" in data:
            vid = data["vorlage_id"]
            if vid:
                meta = self.vorlagen.get(str(vid))
                if meta is None or meta.get("zweck") != "foto":
                    raise VorlageError(422, "Das Referenzfoto gibt es nicht (mehr). Bitte neu hochladen.")
            out["vorlage_id"] = vid or None
        if "seed" in data and data["seed"] is not None:
            if not _valid_seed(data["seed"]):
                raise VorlageError(422, "Der Seed ist eine ganze Zahl von 0 bis 4294967295.")
            out["seed"] = int(data["seed"])
        if "fester_seed" in data and data["fester_seed"] is not None:
            if not isinstance(data["fester_seed"], bool):
                raise VorlageError(422, "„fester_seed“ braucht true oder false.")
            out["fester_seed"] = data["fester_seed"]
        return out

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        items = self.list()
        if len(items) >= MAX_FIGUREN:
            raise VorlageError(409, f"Höchstens {MAX_FIGUREN} Figuren.")
        fields = self._check({"beschreibung": "", "vorlage_id": None, "fester_seed": True, **data})
        if "name" not in fields:
            raise VorlageError(422, "Die Figur braucht einen Namen.")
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
        """„@Mia“ im Prompt durch „Mia (Beschreibung)“ ersetzen; liefert die gefundenen Figuren.

        Unbekannte @-Namen bleiben stehen. Mehr als MAX_FIGUREN_JE_BILD Figuren -> VorlageError.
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
            raise VorlageError(422, f"Höchstens {MAX_FIGUREN_JE_BILD} Figuren pro Bild.")
        return text, found


def public_figur(f: dict[str, Any]) -> dict[str, Any]:
    out = {k: f.get(k) for k in ("id", "name", "beschreibung", "vorlage_id", "seed", "created_at", "updated_at")}
    out["fester_seed"] = f.get("fester_seed", True) is not False
    out["bild_url"] = f"/api/vorlagen/{f['vorlage_id']}/bild" if f.get("vorlage_id") else None
    return out


def _valid_seed(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2**32 - 1
