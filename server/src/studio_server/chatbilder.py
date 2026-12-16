"""Bilder im Chat (daten/chatbilder): Fotos, Belege, eigene Bilder, die Qwen3.6 ansehen soll.

- Gespeichert wird nur eine bereinigte JPEG-Kopie: nach EXIF gedreht, ohne EXIF, GPS,
  ICC-Profil und Kommentare, größte Kante `CHAT_IMAGE_SIDE` (1024 px, Labor 16.12.2026:
  ~800 Prompt-Token je Bild). HEIC geht über pillow-heif.
- Ordner 0700, Dateien 0600. Ein Bild gehört nach dem Senden zu seiner Nachricht
  (`sent`); nie gesendete Bilder räumt `prune` nach 24 h weg.
- Gesendete Bilder bleiben, solange ein Chat sie zeigt (auch einer im Papierkorb der Chats).
  Zeigt sie keiner mehr (Chat endgültig gelöscht), räumt `prune_orphans` sie weg.
"""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from . import bildwerk
from .storage import now_iso, read_json, write_json

ID_RE = re.compile(r"^cb-[0-9a-f]{16}$")
CHAT_IMAGE_SIDE = 1024
MAX_IMAGE_BYTES = 40 * 1024 * 1024
MAX_IMAGES_PER_MESSAGE = 4
# So viele Bilder sieht Qwen höchstens auf einmal (die neuesten im Verlauf); ältere
# erscheinen nur noch als Hinweis im Text. Jedes Bild kostet ~800 Token Vorrechnen.
MAX_IMAGES_IN_CONTEXT = 6
TOKENS_PER_IMAGE = 850
PRUNE_AGE_SECONDS = 24 * 3600
# Gesendet, aber in keinem Chat: erst nach dieser Zeit weg (zwischen „gesendet“ und dem
# Speichern der Nachricht vergeht ein Augenblick)
ORPHAN_AGE_SECONDS = 3600
_DECODE_SLOT = threading.Semaphore(1)


class ChatImageError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _short_name(name: str | None) -> str:
    base = os.path.basename(name or "").strip() or "Bild"
    return base[:80]


class ChatImageStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass

    def path(self, image_id: str) -> Path | None:
        if not ID_RE.match(image_id or ""):
            return None
        p = self.root / f"{image_id}.jpg"
        return p if p.is_file() else None

    def get(self, image_id: str) -> dict[str, Any] | None:
        if not ID_RE.match(image_id or ""):
            return None
        meta = read_json(self.root / f"{image_id}.json")
        if not isinstance(meta, dict) or self.path(image_id) is None:
            return None
        return meta

    def save(self, data: bytes, name: str | None, source: str = "upload") -> dict[str, Any]:
        """Foto prüfen, verkleinern, bereinigen und ablegen. Wirft ChatImageError (413/422)."""
        if len(data) > MAX_IMAGE_BYTES:
            raise ChatImageError(413, f"Das Bild ist zu groß (höchstens {MAX_IMAGE_BYTES // (1024 * 1024)} MB).")
        try:
            # Höchstens ein Bild gleichzeitig dekodieren (bis 100 MP, neben Qwen oder einem Render)
            with _DECODE_SLOT:
                jpeg, w, h = bildwerk.normalize_photo(data, max_side=CHAT_IMAGE_SIDE, out_format="JPEG")
        except bildwerk.BildwerkError as exc:
            raise ChatImageError(422, str(exc)) from exc
        self._ensure()
        image_id = "cb-" + secrets.token_hex(8)
        target = self.root / f"{image_id}.jpg"
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(jpeg)
            f.flush()
            os.fsync(f.fileno())
        meta = {
            "id": image_id,
            "name": _short_name(name),
            "width": w,
            "height": h,
            "bytes": len(jpeg),
            "source": source,
            "created_at": now_iso(),
            "sent": False,
        }
        write_json(self.root / f"{image_id}.json", meta, mode=0o600)
        return meta

    def take(self, ids: list[str], newly: list[str] | None = None) -> list[dict[str, Any]]:
        """Für eine Nachricht: Bilder in dieser Reihenfolge, als gesendet markiert. 409, wenn eins fehlt.

        `newly` sammelt die Ids, die erst jetzt als gesendet gelten (für `unsend`, falls die
        Nachricht doch nicht entsteht).
        """
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for image_id in ids:
            if image_id in seen:
                continue
            seen.add(image_id)
            meta = self.get(image_id)
            if meta is None:
                raise ChatImageError(409, "Ein angehängtes Bild gibt es nicht mehr. Häng es noch einmal an.")
            out.append(meta)
        if len(out) > MAX_IMAGES_PER_MESSAGE:
            raise ChatImageError(422, f"Höchstens {MAX_IMAGES_PER_MESSAGE} Bilder pro Nachricht.")
        for meta in out:
            if not meta.get("sent"):
                meta["sent"] = True
                write_json(self.root / f"{meta['id']}.json", meta, mode=0o600)
                if newly is not None:
                    newly.append(meta["id"])
        return [public(m) for m in out]

    def unsend(self, ids: list[str]) -> int:
        """Die Nachricht kam nicht zustande: Bilder wieder als nicht gesendet führen."""
        n = 0
        for image_id in ids:
            meta = self.get(image_id)
            if meta is None or not meta.get("sent"):
                continue
            meta["sent"] = False
            write_json(self.root / f"{image_id}.json", meta, mode=0o600)
            n += 1
        return n

    def discard(self, image_id: str) -> bool:
        """Angehängt, aber nicht gesendet: wieder entfernen. Gesendete Bilder bleiben."""
        meta = self.get(image_id)
        if meta is None or meta.get("sent"):
            return False
        return self._delete(image_id)

    def _delete(self, image_id: str) -> bool:
        found = False
        for suffix in (".jpg", ".json"):
            try:
                (self.root / f"{image_id}{suffix}").unlink()
                found = True
            except FileNotFoundError:
                pass
        return found

    def prune(self, now: float | None = None, max_age: float = PRUNE_AGE_SECONDS) -> int:
        """Nie gesendete Bilder entfernen, die älter als `max_age` sind."""
        now = time.time() if now is None else now
        removed = 0
        try:
            entries = list(self.root.glob("cb-*.json"))
        except OSError:
            return 0
        for meta_path in entries:
            image_id = meta_path.stem
            if not ID_RE.match(image_id):
                continue
            meta = read_json(meta_path)
            if isinstance(meta, dict) and meta.get("sent"):
                continue
            try:
                age = now - meta_path.stat().st_mtime
            except OSError:
                continue
            if age >= max_age and self._delete(image_id):
                removed += 1
        return removed


    def prune_orphans(self, in_use: set[str], now: float | None = None, min_age: float = ORPHAN_AGE_SECONDS) -> int:
        """Gesendete Bilder entfernen, die kein Chat mehr zeigt (auch keiner im Papierkorb)."""
        now = time.time() if now is None else now
        removed = 0
        try:
            entries = list(self.root.glob("cb-*.json"))
        except OSError:
            return 0
        for meta_path in entries:
            image_id = meta_path.stem
            if not ID_RE.match(image_id) or image_id in in_use:
                continue
            meta = read_json(meta_path)
            if not (isinstance(meta, dict) and meta.get("sent")):
                continue  # nie gesendet: das regelt `prune` (24 h)
            try:
                age = now - meta_path.stat().st_mtime
            except OSError:
                continue
            if age >= min_age and self._delete(image_id):
                removed += 1
        return removed


def public(meta: dict[str, Any]) -> dict[str, Any]:
    return {k: meta.get(k) for k in ("id", "name", "width", "height")}


def message_image_ids(message: dict[str, Any]) -> list[str]:
    images = message.get("images") or []
    return [str(i.get("id")) for i in images if isinstance(i, dict) and ID_RE.match(str(i.get("id") or ""))]
