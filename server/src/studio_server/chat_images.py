"""Images in the chat (data/chat-images, legacy daten/chatbilder): photos, receipts, own
images that Qwen3.6 should look at.

- Only a cleaned JPEG copy is stored: rotated by EXIF, without EXIF, GPS, ICC profile and
  comments, longest edge `CHAT_IMAGE_SIDE` (1024 px, lab 2026-12-16: ~800 prompt tokens
  per image). HEIC works through pillow-heif.
- Folders 0700, files 0600. After sending, an image belongs to its message (`sent`);
  `prune` removes images never sent after 24 h.
- Sent images stay as long as a chat shows them (also one in the chats' trash folder). If
  none shows them any more (chat deleted for good), `prune_orphans` removes them.

Error texts come from the catalog (`chatimages.*`).
"""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Collection

from . import image_tools, i18n
from .i18n import msg
from .storage import now_iso, read_json, write_json

i18n.register({
    "chatimages.default_name": {"en": "Image", "de": "Bild"},
    "chatimages.too_big": {"en": "The image is too large (at most {mb} MB).", "de": "Das Bild ist zu groß (höchstens {mb} MB)."},
    "chatimages.gone": {
        "en": "An attached image no longer exists. Attach it again.",
        "de": "Ein angehängtes Bild gibt es nicht mehr. Häng es noch einmal an.",
    },
    "chatimages.too_many": {"en": "At most {max} images per message.", "de": "Höchstens {max} Bilder pro Nachricht."},
})

ID_RE = re.compile(r"^cb-[0-9a-f]{16}$")
CHAT_IMAGE_SIDE = 1024
MAX_IMAGE_BYTES = 40 * 1024 * 1024
MAX_IMAGES_PER_MESSAGE = 4
# Qwen sees at most this many images at once (the newest in the history); older ones only
# appear as a note in the text. Every image costs ~800 tokens of prefill.
MAX_IMAGES_IN_CONTEXT = 6
TOKENS_PER_IMAGE = 850
PRUNE_AGE_SECONDS = 24 * 3600
# sent, but in no chat: only removed after this time (a moment passes between "sent" and
# saving the message)
ORPHAN_AGE_SECONDS = 3600
_DECODE_SLOT = threading.Semaphore(1)


class ChatImageError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _short_name(name: str | None) -> str:
    base = os.path.basename(name or "").strip() or msg("chatimages.default_name")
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
        """Check, shrink, clean and store a photo. Raises ChatImageError (413/422)."""
        if len(data) > MAX_IMAGE_BYTES:
            raise ChatImageError(413, msg("chatimages.too_big", mb=MAX_IMAGE_BYTES // (1024 * 1024)))
        try:
            # decode at most one image at a time (up to 100 MP, next to Qwen or a render)
            with _DECODE_SLOT:
                jpeg, w, h = image_tools.normalize_photo(data, max_side=CHAT_IMAGE_SIDE, out_format="JPEG")
        except image_tools.BildwerkError as exc:
            raise ChatImageError(422, str(exc)) from exc
        self._ensure()
        image_id = "cb-" + secrets.token_hex(8)
        target = self.root / f"{image_id}.jpg"
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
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

    def take(self, ids: list[str], newly: list[str] | None = None, temporary: bool = False) -> list[dict[str, Any]]:
        """For a message: images in this order, marked as sent. 409 if one is missing.

        `newly` collects the ids that only now count as sent (for `unsend`, in case the
        message is not created after all). `temporary`: for a temporary chat; such images are
        deleted with it, and at the latest at the next start.
        """
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for image_id in ids:
            if image_id in seen:
                continue
            seen.add(image_id)
            meta = self.get(image_id)
            if meta is None:
                raise ChatImageError(409, msg("chatimages.gone"))
            out.append(meta)
        if len(out) > MAX_IMAGES_PER_MESSAGE:
            raise ChatImageError(422, msg("chatimages.too_many", max=MAX_IMAGES_PER_MESSAGE))
        for meta in out:
            if not meta.get("sent"):
                meta["sent"] = True
                if temporary:
                    meta["temporary"] = True
                write_json(self.root / f"{meta['id']}.json", meta, mode=0o600)
                if newly is not None:
                    newly.append(meta["id"])
        return [public(m) for m in out]

    def unsend(self, ids: list[str]) -> int:
        """The message was not created: list the images as not sent again."""
        n = 0
        for image_id in ids:
            meta = self.get(image_id)
            if meta is None or not meta.get("sent"):
                continue
            meta["sent"] = False
            meta.pop("temporary", None)  # the next message may belong to a saved chat
            write_json(self.root / f"{image_id}.json", meta, mode=0o600)
            n += 1
        return n

    def keep(self, ids: Collection[str]) -> None:
        """The temporary chat with these images is a saved one now."""
        for image_id in ids:
            meta = self.get(image_id)
            if meta is not None and meta.pop("temporary", None):
                write_json(self.root / f"{image_id}.json", meta, mode=0o600)

    def forget(self, ids: Collection[str]) -> int:
        """Their chat was deleted for good, and no other chat shows them."""
        return sum(self._delete(i) for i in ids if ID_RE.match(i))

    def temporary(self) -> set[str]:
        """Ids with the mark of a temporary chat."""
        metas = ((path.stem, read_json(path)) for path in self.root.glob("cb-*.json"))
        return {image_id for image_id, meta in metas if isinstance(meta, dict) and meta.get("temporary")}

    def drop_temporary(self, in_use: Collection[str] = ()) -> int:
        """At start: images of temporary chats that ended with the last run.

        `in_use`: images that saved or deleted chats show. They stay, whatever their mark says:
        a chat can be kept at any moment of a send."""
        ids = self.temporary()
        self.keep(ids & set(in_use))
        return self.forget(ids - set(in_use))

    def discard(self, image_id: str) -> bool:
        """Attached but not sent: remove again. Sent images stay."""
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

    def prune(self, now: float | None = None, max_age: float = PRUNE_AGE_SECONDS, keep: Collection[str] = ()) -> int:
        """Remove never-sent images older than `max_age`, except `keep`."""
        now = time.time() if now is None else now
        removed = 0
        try:
            entries = list(self.root.glob("cb-*.json"))
        except OSError:
            return 0
        for meta_path in entries:
            image_id = meta_path.stem
            if not ID_RE.match(image_id) or image_id in keep:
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
        """Remove sent images no chat shows any more (not even one in the trash folder)."""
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
                continue  # never sent: `prune` handles that (24 h)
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
    images = message.get("images")
    return [str(i.get("id")) for i in (images if isinstance(images, list) else []) if isinstance(i, dict) and ID_RE.match(str(i.get("id") or ""))]
