"""Galerie: Bilder in medien/bilder mit je einer .json-Metadatei."""

from __future__ import annotations

import os
import re
import secrets
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .storage import now_iso, read_json, unique_target, write_json

SHEET_IN_NAME_RE = re.compile(r"B-(\d{1,9})(?![0-9])")
THUMB_SIZE = 512
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,120}$")
MEDIA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,120}\.(png|jpg|jpeg|webp)$", re.IGNORECASE)


def _extension(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".png"


class ImageStore:
    def __init__(self, bilder_dir: Path, trash_dir: Path, thumbs_dir: Path | None = None) -> None:
        self.dir = bilder_dir
        self.trash = trash_dir
        self.thumbs = thumbs_dir or bilder_dir.parent / "vorschau"
        self._index: dict[str, dict[str, Any]] = {}
        self._mtime: int | None = None

    # ---- Index ------------------------------------------------------------
    def _refresh(self) -> None:
        try:
            mtime = self.dir.stat().st_mtime_ns
        except FileNotFoundError:
            self._index, self._mtime = {}, None
            return
        if mtime == self._mtime:
            return
        index: dict[str, dict[str, Any]] = {}
        for meta_path in self.dir.glob("*.json"):
            image_id = meta_path.stem
            if not ID_RE.match(image_id):
                continue
            meta = read_json(meta_path)
            if not isinstance(meta, dict):
                continue
            file = meta.get("file")
            if not isinstance(file, str) or not MEDIA_RE.match(file) or not (self.dir / file).is_file():
                continue
            meta["id"] = image_id
            meta["url"] = f"/media/{file}"
            meta["thumb_url"] = f"/media/vorschau/{file}"
            index[image_id] = meta
        self._index = index
        self._mtime = mtime

    def _sorted_ids(self) -> list[str]:
        return sorted(self._index, reverse=True)

    # ---- Lesen ------------------------------------------------------------
    def list(self, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
        self._refresh()
        ids = self._sorted_ids()
        if cursor:
            ids = [i for i in ids if i < cursor]
        page = ids[:limit]
        return {
            "items": [self._index[i] for i in page],
            "next_cursor": page[-1] if len(ids) > limit and page else None,
            "total": len(self._index),
        }

    def count(self) -> int:
        self._refresh()
        return len(self._index)

    def all(self) -> list[dict[str, Any]]:
        """Alle Galerie-Einträge, neueste zuerst (für den Export)."""
        self._refresh()
        return [self._index[i] for i in self._sorted_ids()]

    def get(self, image_id: str) -> dict[str, Any] | None:
        if not ID_RE.match(image_id or ""):
            return None
        self._refresh()
        return self._index.get(image_id)

    def media_path(self, filename: str) -> Path | None:
        """Nur einfache Dateinamen direkt in medien/bilder (kein Pfad-Durchgriff)."""
        if not filename or not MEDIA_RE.match(filename):
            return None
        base = self.dir.resolve()
        path = (base / filename).resolve()
        if path.parent != base or not path.is_file():
            return None
        return path

    # ---- Schreiben --------------------------------------------------------
    def _new_id(self, sheet: str) -> str:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base_id = re.sub(r"[^A-Za-z0-9_-]", "", f"{stamp}-{sheet}") or stamp
        image_id = base_id
        n = 2
        while (self.dir / f"{image_id}.json").exists() or any(
            (self.dir / f"{image_id}{ext}").exists() for ext in (".png", ".jpg", ".webp")
        ):
            image_id = f"{base_id}-{n}"
            n += 1
        return image_id

    def save(self, data: bytes, meta: dict[str, Any], sheet: str) -> dict[str, Any]:
        self.dir.mkdir(parents=True, exist_ok=True)
        image_id = self._new_id(sheet)
        file = f"{image_id}{_extension(data)}"
        (self.dir / file).write_bytes(data)
        return self._write_record(image_id, file, len(data), meta, sheet)

    def adopt(self, path: Path, meta: dict[str, Any], sheet: str) -> dict[str, Any]:
        """Fertige Datei (gleiches Dateisystem) atomar in die Galerie verschieben."""
        self.dir.mkdir(parents=True, exist_ok=True)
        image_id = self._new_id(sheet)
        with path.open("rb") as f:
            head = f.read(16)
        file = f"{image_id}{_extension(head)}"
        size = path.stat().st_size
        os.replace(path, self.dir / file)
        try:
            return self._write_record(image_id, file, size, meta, sheet)
        except BaseException:
            # ohne Metadatei wäre das Bild unsichtbar: zurück in den Arbeitsordner
            try:
                os.replace(self.dir / file, path)
            except OSError:
                pass
            raise

    def _write_record(self, image_id: str, file: str, size: int, meta: dict[str, Any], sheet: str) -> dict[str, Any]:
        record = {
            **meta,
            "id": image_id,
            "file": file,
            "sheet": sheet,
            "created_at": meta.get("created_at") or now_iso(),
            "bytes": size,
        }
        record.pop("url", None)
        record.pop("thumb_url", None)
        write_json(self.dir / f"{image_id}.json", record)
        record["url"] = f"/media/{file}"
        record["thumb_url"] = f"/media/vorschau/{file}"
        self._refresh()
        self._index[image_id] = record
        return record

    def delete(self, image_id: str) -> bool:
        meta = self.get(image_id)
        if meta is None:
            return False
        self.trash.mkdir(parents=True, exist_ok=True)
        for name in (meta["file"], f"{image_id}.json"):
            src = self.dir / name
            if src.exists():
                shutil.move(str(src), str(unique_target(self.trash, name)))
        self._index.pop(image_id, None)
        self._mtime = None
        # Vorschau ist nur ein Cache und kann weg
        try:
            (self.thumbs / _thumb_name(meta["file"])).unlink(missing_ok=True)
        except OSError:
            pass
        return True

    def max_sheet_number(self) -> int:
        """Höchste Blattnummer in Galerie und Papierkorb (aus den Dateinamen)."""
        highest = 0
        for directory in (self.dir, self.trash):
            try:
                names = [p.name for p in directory.iterdir()]
            except FileNotFoundError:
                continue
            for name in names:
                for m in SHEET_IN_NAME_RE.finditer(name):
                    highest = max(highest, int(m.group(1)))
        return highest

    # ---- Vorschaubilder -------------------------------------------------
    def thumb_path(self, filename: str) -> Path | None:
        """Vorschau (WebP, max. 512 px) zu einem Bild in medien/bilder.

        Wird beim ersten Abruf erzeugt und in medien/vorschau zwischengespeichert.
        None, wenn das Bild nicht existiert. Lässt es sich nicht dekodieren, kommt
        das Original zurück.
        """
        source = self.media_path(filename)
        if source is None:
            return None
        target = self.thumbs / _thumb_name(filename)
        try:
            if target.is_file() and target.stat().st_mtime_ns >= source.stat().st_mtime_ns:
                return target
        except OSError:
            pass
        tmp = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
        try:
            from PIL import Image

            self.thumbs.mkdir(parents=True, exist_ok=True)
            with Image.open(source) as im:
                im.thumbnail((THUMB_SIZE, THUMB_SIZE))
                out = im if im.mode in ("RGB", "RGBA") else im.convert("RGBA" if "A" in im.getbands() else "RGB")
                out.save(tmp, "WEBP", quality=80, method=4)
            os.replace(tmp, target)
            return target
        except Exception:  # noqa: BLE001 - kaputtes Bild: Original ausliefern
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return source


def _thumb_name(filename: str) -> str:
    return f"{os.path.splitext(filename)[0]}.webp"
