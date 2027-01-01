"""Gallery: images in the images folder of the media folder, each with a .json metadata file.

Also (2026-12-16): favorite and stars in the .json (`update`), filter and search over
the whole gallery (`list` with preset, favorit, sterne, q) and a trash
with restore (`trash_list`, `restore`). Images from before 3.0 may be a pair of draft and
final (`decorate`: draft/final_id; `stapeln` hides drafts that have a final); new ones never are.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import secrets
import shutil
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import platform_support
from .image_tools import PHOTO_MAX_PIXELS, PICTURE_FORMATS, fold, search_text
from .storage import file_time, fitting, mend, name_damaged, now_iso, read_json, unique_target, write_json

log = logging.getLogger("studio.images")

SHEET_IN_NAME_RE = re.compile(r"B-(\d{1,9})(?![0-9])")
THUMB_SIZE = 512
LARGE_PIXELS = 16_000_000  # previews of larger pictures are made one after another: each takes its pixels in memory
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,120}$")
MEDIA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,120}\.(png|jpg|jpeg|webp)$", re.IGNORECASE)
MAX_STARS = 5
# Fields only the view needs (never written to the .json)
# Automatic emptying of the Trash is announced this long before (see expire_trash)
TRASH_NOTICE = timedelta(days=1)
TRASH_DEADLINES = ".auto-delete.json"
VIEW_FIELDS = ("url", "thumb_url", "draft", "final_id", "source")
# Sheet number as people type it: "B-0012", "b12", "B 12", "0012" or "12"
# b\s*(?:-\s*)? instead of b\s*-?\s*: two adjacent \s* could split a run of spaces in many ways
# (CodeQL py/polynomial-redos); the input is also capped below.
SHEET_QUERY_RE = re.compile(r"^\s*(?:b\s*(?:-\s*)?)?0*(\d{1,9})\s*$", re.IGNORECASE)


def sheet_number(text: str | None) -> int | None:
    """Number from a typed sheet number, else None."""
    m = SHEET_QUERY_RE.match((text or "")[:64])
    return int(m.group(1)) if m else None


def sheet_label(number: int) -> str:
    return f"B-{number:04d}"


def _extension(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".png"


# What the gallery and the page sort, compare, join and show
_SHAPE = {
    **dict.fromkeys(("file", "prompt", "negative_prompt", "created_at", "job_id", "parent_id", "source_image_id", "preset", "art",
                     "group", "projekt_id", "sheet", "trashed_at", "trash_file", "engine", "engine_label", "model", "model_name",
                     "chat_id", "storyboard_id", "nachtschicht_id", "anweisung", "prompt_raw", "prompt_scene", "beschreibung",
                     "beschreibung_modell"), str),
    **dict.fromkeys(("width", "height", "seed", "seconds", "duration_seconds", "steps", "steps_sampled", "strength", "upscale",
                     "group_index", "group_size"), (int, float)),
    "tags": [str], "figuren": [str], "vorlage": {"rolle": str, "staerke": (int, float)},
}


def _readable(meta: Any) -> dict[str, Any] | None:
    """Metadata without fields of the wrong kind: one damaged file (a restored backup, for
    example) must not break the whole gallery. None if it is no metadata at all."""
    meta = fitting(meta, _SHAPE)
    if meta is None:
        return None
    for key in VIEW_FIELDS:
        meta.pop(key, None)
    meta["prompt"] = meta.get("prompt") or ""
    if "sterne" in meta:
        try:
            meta["sterne"] = max(0, min(MAX_STARS, int(meta["sterne"] or 0)))
        except (TypeError, ValueError, OverflowError):
            meta["sterne"] = 0
    return meta


def _measured(picture: Path) -> dict[str, int]:
    from PIL import Image
    try:
        with Image.open(picture, formats=PICTURE_FORMATS) as image:
            return {"width": image.width, "height": image.height}
    except (OSError, ValueError, Image.DecompressionBombError):
        return {}


class ImageStore:
    def __init__(self, bilder_dir: Path, trash_dir: Path, thumbs_dir: Path | None = None, broken_dir: Path | None = None) -> None:
        self.dir = bilder_dir
        self.broken_dir = broken_dir
        self.trash = trash_dir
        self.thumbs = thumbs_dir or bilder_dir.parent / "vorschau"
        self._index: dict[str, dict[str, Any]] = {}
        self._mtime: int | None = None
        self._own = 0  # changes of our own, which the index already has
        self._swap = threading.Lock()
        self._trash_cache: tuple[int, list[tuple[str, dict[str, Any]]]] | None = None
        self._deadlines: dict[str, dict[str, str]] | None = None
        self._deadline_lock = threading.RLock()
        self._large = threading.Lock()

    # ---- Index ------------------------------------------------------------
    def _refresh(self) -> None:
        own = self._own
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
            meta = _readable(read_json(meta_path)) or self._mended(meta_path)
            if meta is None:
                continue
            file = meta.get("file")
            if not isinstance(file, str) or not MEDIA_RE.match(file) or not (self.dir / file).is_file():
                continue
            meta["id"] = image_id
            meta["url"] = f"/media/{file}"
            meta["thumb_url"] = f"/media/vorschau/{file}"
            index[image_id] = meta
        with self._swap:
            if own == self._own:  # otherwise another thread wrote while this one read: the index knows more
                self._index, self._mtime = index, mtime

    def _mended(self, note: Path) -> dict[str, Any] | None:
        """A damaged note must not hide the picture beside it: what cannot be read of it is missing from then on."""
        picture = next((p for ext in (".png", ".jpg", ".jpeg", ".webp") if (p := note.with_suffix(ext)).is_file()), None)
        if picture is None or self.broken_dir is None:
            return None
        try:
            return _readable(mend(note, lambda part: isinstance(part, dict) and "file" in part, self.broken_dir, lambda part: {
                "prompt": "", "sheet": match[0] if (match := SHEET_IN_NAME_RE.search(note.stem)) else None, "created_at": file_time(picture), **_measured(picture),
                **(part if isinstance(part, dict) else {}), "id": note.stem, "file": picture.name}))
        except OSError:
            name_damaged(log, note)
            return None

    def _sorted_ids(self) -> list[str]:
        return sorted(self._index, reverse=True)

    def _pairs(self) -> tuple[dict[str, str], dict[str, str]]:
        """(draft image -> newest final, final -> draft image) via parent_id or source_image_id."""
        by_job = {m.get("job_id"): i for i, m in self._index.items() if m.get("job_id")}
        draft_of: dict[str, str] = {}
        final_of: dict[str, str] = {}
        for image_id in sorted(self._index):  # oldest first: the newest final wins
            meta = self._index[image_id]
            if meta.get("preset") != "final" or meta.get("art") in ("hochskalieren", "bearbeiten", "retusche"):
                continue
            draft = meta.get("source_image_id") if meta.get("art") == "verfeinern" else None
            draft = draft or by_job.get(meta.get("parent_id"))
            if not draft or draft not in self._index or self._index[draft].get("preset") != "entwurf":
                continue
            draft_of[image_id] = draft
            final_of[draft] = image_id
        return final_of, draft_of

    def decorate(self, meta: dict[str, Any], pairs: tuple[dict[str, str], dict[str, str]] | None = None) -> dict[str, Any]:
        """Entry for the API and events: favorite/stars always set, pair and source image linked."""
        self._refresh()
        final_of, draft_of = pairs if pairs is not None else self._pairs()
        out = dict(meta)
        out["favorit"] = bool(meta.get("favorit"))
        out["sterne"] = int(meta.get("sterne") or 0)
        image_id = meta.get("id")
        if image_id in final_of:
            out["final_id"] = final_of[image_id]
        draft_id = draft_of.get(image_id)
        if draft_id:
            d = self._index[draft_id]
            out["draft"] = {"id": draft_id, "sheet": d.get("sheet"), "url": d.get("url"), "thumb_url": d.get("thumb_url"),
                            "width": d.get("width"), "height": d.get("height")}
        src_id = meta.get("source_image_id")
        if src_id and src_id in self._index and src_id != draft_id:
            s = self._index[src_id]
            out["source"] = {"id": src_id, "sheet": s.get("sheet"), "thumb_url": s.get("thumb_url")}
        return out

    @staticmethod
    def _matches(meta: dict[str, Any], preset: str | None, favorit: bool | None, sterne: int | None,
                 terms: list[str], gruppe: str | None, projekt: str | None = None) -> bool:
        if projekt and meta.get("projekt_id") != projekt:
            return False
        if preset and meta.get("preset") != preset:
            return False
        if favorit is not None and bool(meta.get("favorit")) != favorit:
            return False
        if sterne and int(meta.get("sterne") or 0) < sterne:
            return False
        if gruppe and meta.get("group") != gruppe:
            return False
        if terms:
            hay = search_text(" ".join(str(meta.get(k) or "") for k in ("prompt", "sheet", "beschreibung", "art", "anweisung")) + " " +
                       " ".join(str(t) for t in (meta.get("tags") or []) if isinstance(t, str)) + " " +
                       " ".join(str(t) for t in (meta.get("figuren") or []) if isinstance(t, str)))
            if not all(t in hay for t in terms):
                return False
        return True

    # ---- Read -------------------------------------------------------------
    def list(
        self,
        cursor: str | None = None,
        limit: int = 50,
        *,
        preset: str | None = None,
        favorit: bool | None = None,
        sterne: int | None = None,
        q: str | None = None,
        stapeln: bool = False,
        gruppe: str | None = None,
        projekt: str | None = None,
    ) -> dict[str, Any]:
        """One page of the gallery, newest first. Filters apply to all images, not just the page.

        `stapeln`: drafts that have a final are left out; the final carries `draft`.
        `total` counts the matches, `total_all` all images.
        """
        self._refresh()
        terms = [t for t in fold(q or "").split() if t][:8]
        pairs = self._pairs()
        final_of = pairs[0]
        ids = [
            i for i in self._sorted_ids()
            if self._matches(self._index[i], preset, favorit, sterne, terms, gruppe, projekt)
            and not (stapeln and i in final_of and final_of[i] in self._index)
        ]
        total = len(ids)
        if cursor:
            ids = [i for i in ids if i < cursor]
        page = ids[:limit]
        return {
            "items": [self.decorate(self._index[i], pairs) for i in page],
            "next_cursor": page[-1] if len(ids) > limit and page else None,
            "total": total,
            "total_all": len(self._index),
        }

    def counts(self, projekt: str | None = None) -> dict[str, int]:
        """Counts for the sidebar views (with `projekt` only the images of that project)."""
        self._refresh()
        items = [m for m in self._index.values() if not projekt or m.get("projekt_id") == projekt]
        final_of, _ = self._pairs()
        stacked = sum(1 for d, f in final_of.items() if d in self._index
                      and (not projekt or (self._index[d].get("projekt_id") == projekt
                                           and self._index.get(f, {}).get("projekt_id") == projekt)))
        return {
            "alle": len(items),
            # "All" shows drafts with a final below their final: that is how many tiles the view has
            "gestapelt": len(items) - stacked,
            "entwurf": sum(1 for m in items if m.get("preset") == "entwurf"),
            "final": sum(1 for m in items if m.get("preset") == "final"),
            "favoriten": sum(1 for m in items if m.get("favorit")),
            "sterne": sum(1 for m in items if m.get("sterne")),
            "papierkorb": self.trash_count(),
        }

    def project_counts(self) -> dict[str, int]:
        """Images per project (project id -> count)."""
        self._refresh()
        out: dict[str, int] = {}
        for meta in self._index.values():
            pid = meta.get("projekt_id")
            if isinstance(pid, str) and pid:
                out[pid] = out.get(pid, 0) + 1
        return out

    def set_project(self, image_ids: list[str], projekt_id: str | None) -> list[dict[str, Any]]:
        """Assign images to a project (None: take them out of the project). Returns the changed ones."""
        changed: list[dict[str, Any]] = []
        for image_id in image_ids:
            meta = self.get(image_id)
            if meta is None or not (self.dir / f"{image_id}.json").is_file():
                continue
            record = {k: v for k, v in meta.items() if k not in VIEW_FIELDS}
            if projekt_id:
                record["projekt_id"] = projekt_id
            else:
                record.pop("projekt_id", None)
            write_json(self.dir / f"{image_id}.json", record)
            record["url"] = meta.get("url")
            record["thumb_url"] = meta.get("thumb_url")
            self._keep(image_id, record)
            changed.append(record)
        pairs = self._pairs()
        return [self.decorate(r, pairs) for r in changed]

    def drop_group(self, image_ids: list[str]) -> int:
        """Take images out of their group (contact sheet), e.g. when a storyboard shot is rendered
        again: otherwise the contact sheet would show two images with the same number."""
        n = 0
        for image_id in image_ids:
            meta = self.get(image_id)
            if meta is None or not meta.get("group") or not (self.dir / f"{image_id}.json").is_file():
                continue
            record = {k: v for k, v in meta.items() if k not in VIEW_FIELDS and k not in ("group", "group_index", "group_size")}
            write_json(self.dir / f"{image_id}.json", record)
            record["url"] = meta.get("url")
            record["thumb_url"] = meta.get("thumb_url")
            self._keep(image_id, record)
            n += 1
        return n

    def count(self) -> int:
        self._refresh()
        return len(self._index)

    def all(self) -> list[dict[str, Any]]:
        """All gallery entries, newest first (for the export)."""
        self._refresh()
        return [self._index[i] for i in self._sorted_ids()]

    def get(self, image_id: str) -> dict[str, Any] | None:
        if not ID_RE.match(image_id or ""):
            return None
        self._refresh()
        return self._index.get(image_id)

    def update(self, image_id: str, *, favorit: bool | None = None, sterne: int | None = None) -> dict[str, Any] | None:
        """Write favorite and stars into the existing .json."""
        meta = self.get(image_id)
        if meta is None:
            return None
        record = {k: v for k, v in meta.items() if k not in VIEW_FIELDS}
        record.update(favorit=bool(meta.get("favorit")), sterne=int(meta.get("sterne") or 0))
        if favorit is not None:
            record["favorit"] = bool(favorit)
        if sterne is not None:
            record["sterne"] = max(0, min(MAX_STARS, int(sterne)))
        write_json(self.dir / f"{image_id}.json", record)
        record["url"] = meta.get("url")
        record["thumb_url"] = meta.get("thumb_url")
        self._keep(image_id, record)
        return self.decorate(record)

    # ---- Image descriptions (idle time, knowledge package) ---------------------
    def annotate(
        self,
        image_id: str,
        *,
        beschreibung: str | None,
        tags: list[str] | None = None,
        model: str | None = None,
    ) -> dict[str, Any] | None:
        """Write a short description and tags into the .json (None: remove them).

        The gallery search (`list` with `q`) also reads `beschreibung` and `tags`. If the image
        is no longer in the gallery (just moved to the Trash), nothing happens: otherwise a
        .json without an image would be left behind.
        """
        meta = self.get(image_id)
        if meta is None:
            return None
        if not (self.dir / f"{image_id}.json").is_file() or not (self.dir / str(meta.get("file"))).is_file():
            return None
        record = {k: v for k, v in meta.items() if k not in VIEW_FIELDS}
        for key in ("beschreibung", "tags", "beschreibung_modell", "beschreibung_am"):
            record.pop(key, None)
        if beschreibung:
            record["beschreibung"] = beschreibung
            record["tags"] = list(tags or [])
            if model:
                record["beschreibung_modell"] = model
            record["beschreibung_am"] = now_iso()
        write_json(self.dir / f"{image_id}.json", record)
        record["url"] = meta.get("url")
        record["thumb_url"] = meta.get("thumb_url")
        self._keep(image_id, record)
        return self.decorate(record)

    def undescribed(self, skip: set[str] | frozenset[str] = frozenset()) -> list[str]:
        """Images without a description, newest first (the latest ones become findable quickly)."""
        self._refresh()
        return [i for i in self._sorted_ids() if not self._index[i].get("beschreibung") and i not in skip]

    def description_counts(self) -> tuple[int, int]:
        """(described, all) for the display in the settings."""
        self._refresh()
        done = sum(1 for m in self._index.values() if m.get("beschreibung"))
        return done, len(self._index)

    def by_sheet(self, number: int) -> tuple[dict[str, Any] | None, bool]:
        """Image with this sheet number (the newest if there are several) and whether it is in the Trash."""
        self._refresh()
        for image_id in self._sorted_ids():
            if sheet_number(self._index[image_id].get("sheet")) == number:
                return self.decorate(self._index[image_id]), False
        in_trash = any(sheet_number(m.get("sheet")) == number for _, m in self._trash_entries())
        return None, in_trash

    def media_path(self, filename: str) -> Path | None:
        """Only plain file names directly in the images folder (no path traversal)."""
        if not filename or not MEDIA_RE.match(filename):
            return None
        base = self.dir.resolve()
        path = (base / filename).resolve()
        if path.parent != base or not path.is_file():
            return None
        return path

    # ---- Write ------------------------------------------------------------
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
        """Move a finished file (same file system) into the gallery atomically."""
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
            # without a metadata file the image would be invisible: back to the work folder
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
        for key in VIEW_FIELDS:
            record.pop(key, None)
        write_json(self.dir / f"{image_id}.json", record)
        record["url"] = f"/media/{file}"
        record["thumb_url"] = f"/media/vorschau/{file}"
        self._refresh()
        self._keep(image_id, record)
        return record

    def delete(self, image_id: str) -> bool:
        """Move to the Trash (the media trash folder); can be restored with `restore`."""
        return bool(self.delete_many([image_id]))

    def delete_many(self, image_ids: list[str]) -> list[str]:
        """Move several images to the Trash; returns the moved IDs.

        Reads the gallery only once and keeps the index up to date itself: otherwise
        every single delete would mean reading all .json files of the gallery again.
        """
        self._refresh()
        index = dict(self._index)
        done: list[str] = []
        for image_id in image_ids:
            meta = index.get(image_id) if ID_RE.match(image_id or "") else None
            if meta is None:
                continue
            self._move_to_trash(image_id, meta)
            index.pop(image_id, None)
            done.append(image_id)
        if done:
            self._index = index
            self._remember_mtime()
        return done

    def _keep(self, image_id: str, record: dict[str, Any]) -> None:
        """The index learns what was just written, so that the gallery need not be read again."""
        with self._swap:
            self._index[image_id] = record
            self._remember_mtime()

    def _remember_mtime(self) -> None:
        """Only our own changes in the folder: keep the index instead of reading everything again."""
        self._own += 1
        try:
            self._mtime = self.dir.stat().st_mtime_ns
        except OSError:
            self._mtime = None

    def _move_to_trash(self, image_id: str, meta: dict[str, Any]) -> None:
        self.trash.mkdir(parents=True, exist_ok=True)
        image_target = unique_target(self.trash, meta["file"])
        json_target = unique_target(self.trash, f"{image_id}.json")
        src_image = self.dir / meta["file"]
        if src_image.exists():
            shutil.move(str(src_image), str(image_target))
        # The .json in the Trash remembers where the file was and when it came
        record = {k: v for k, v in meta.items() if k not in VIEW_FIELDS}
        record.update(trashed_at=now_iso(), trash_file=image_target.name)
        write_json(json_target, record)
        try:
            (self.dir / f"{image_id}.json").unlink()
        except FileNotFoundError:
            pass
        # The preview is only a cache and can go
        try:
            (self.thumbs / _thumb_name(meta["file"])).unlink(missing_ok=True)
        except OSError:
            pass

    # ---- Trash -------------------------------------------------------------
    def _trash_entries(self) -> list[tuple[str, dict[str, Any]]]:
        """(entry ID = name of the .json in the Trash, metadata) with an existing image file."""
        try:
            mtime = self.trash.stat().st_mtime_ns
        except OSError:
            return []
        cached = getattr(self, "_trash_cache", None)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        try:
            paths = list(self.trash.glob("*.json"))
        except OSError:
            return []
        out = []
        for meta_path in paths:
            entry_id = meta_path.stem
            if not ID_RE.match(entry_id):
                continue
            meta = _readable(read_json(meta_path))
            if meta is None:
                continue
            file = meta.get("trash_file") or meta.get("file")
            if not isinstance(file, str) or not MEDIA_RE.match(file) or not (self.trash / file).is_file():
                continue
            out.append((entry_id, meta))
        self._trash_cache = (mtime, out)
        return out

    def trash_count(self) -> int:
        return len(self._trash_entries())

    def trash_list(self) -> list[dict[str, Any]]:
        """Images in the Trash, most recently trashed first."""
        items = []
        for entry_id, meta in self._trash_entries():
            file = meta.get("trash_file") or meta["file"]
            try:
                size = (self.trash / file).stat().st_size
            except OSError:  # removed by hand in this moment
                size = 0
            items.append({
                **{k: v for k, v in meta.items() if k not in VIEW_FIELDS},
                "bytes": size,
                "id": entry_id,
                "image_id": meta.get("id") or entry_id,
                "url": f"/media/papierkorb/{file}",
                "thumb_url": f"/media/papierkorb/vorschau/{file}",
            })
        items.sort(key=lambda m: (m.get("trashed_at") or "", m["id"]), reverse=True)
        return items

    def restore(self, entry_id: str) -> dict[str, Any] | None:
        """From the Trash back into the gallery (under the old ID, else a free one)."""
        restored = self.restore_many([entry_id])
        return restored[0][1] if restored else None

    def restore_many(self, entry_ids: list[str]) -> list[tuple[str, dict[str, Any]]]:
        """Restore several entries; returns (requested ID, image) per restored entry.

        Trash and gallery are each read only once (undo after a bulk move to the
        Trash with up to 200 images).
        """
        entries = dict(self._trash_entries())
        self._refresh()
        index = dict(self._index)
        done: list[tuple[str, str]] = []
        for asked in entry_ids:
            if not ID_RE.match(asked or ""):
                continue
            entry_id = asked
            if entry_id not in entries:
                # Undo from the interface only knows the old image ID: take the newest entry for it
                matches = sorted((m.get("trashed_at") or "", e) for e, m in entries.items() if m.get("id") == entry_id)
                if not matches:
                    continue
                entry_id = matches[-1][1]
            meta = entries.pop(entry_id)
            record = self._restore_entry(entry_id, meta)
            index[record["id"]] = record
            done.append((asked, record["id"]))
        if not done:
            return []
        self._index = index
        self._remember_mtime()
        pairs = self._pairs()
        return [(asked, self.decorate(self._index[image_id], pairs)) for asked, image_id in done
                if image_id in self._index]

    def _restore_entry(self, entry_id: str, meta: dict[str, Any]) -> dict[str, Any]:
        meta_path = self.trash / f"{entry_id}.json"
        file = meta.get("trash_file") or meta.get("file")
        image_id = str(meta.get("id") or entry_id)
        ext = os.path.splitext(file)[1].lower()
        if not ID_RE.match(image_id) or (self.dir / f"{image_id}.json").exists() or any(
            (self.dir / f"{image_id}{e}").exists() for e in (".png", ".jpg", ".jpeg", ".webp")
        ):
            image_id = self._new_id(str(meta.get("sheet") or "B"))
        self.dir.mkdir(parents=True, exist_ok=True)
        new_file = f"{image_id}{ext}"
        shutil.move(str(self.trash / file), str(self.dir / new_file))
        record = {k: v for k, v in meta.items() if k not in VIEW_FIELDS and k not in ("trashed_at", "trash_file")}
        record.update(id=image_id, file=new_file, restored_at=now_iso())
        write_json(self.dir / f"{image_id}.json", record)
        meta_path.unlink(missing_ok=True)
        try:
            (self.trash_thumbs / _thumb_name(file)).unlink(missing_ok=True)
        except OSError:
            pass
        record["url"] = f"/media/{new_file}"
        record["thumb_url"] = f"/media/vorschau/{new_file}"
        return record

    def purge_trash(self, days: int, now: datetime | None = None) -> int:
        """Delete images for good that have been in the Trash for longer than `days` days.

        At once, so only right after the person confirmed the deadline and the number of images in
        Settings; everything later goes through `expire_trash`. Entries without a readable date
        stay. Returns the number of deleted images.
        """
        if days <= 0:
            return 0
        current = now or datetime.now(timezone.utc)
        return self._delete_for_good([
            (entry_id, meta) for entry_id, meta in self._trash_entries()
            if (trashed := parse_time(meta.get("trashed_at"))) is not None
            and (current - trashed).total_seconds() >= days * 86400
        ])

    def _delete_for_good(self, entries: list[tuple[str, dict[str, Any]]]) -> int:
        removed = 0
        for entry_id, meta in entries:
            file = meta.get("trash_file") or meta.get("file")
            try:
                (self.trash / file).unlink(missing_ok=True)
                (self.trash / f"{entry_id}.json").unlink(missing_ok=True)
            except OSError:
                continue
            try:
                (self.trash_thumbs / _thumb_name(file)).unlink(missing_ok=True)
            except OSError:
                pass
            removed += 1
        if removed:
            self._trash_cache = None
        return removed

    def hand_over(self, entry_ids: list[str], name: str) -> tuple[int, Path | None]:
        """These images of the Trash leave Studio, into the Trash of the computer: nothing is deleted here.

        They go together, each with its note, in a folder called `name`; in several where one would be too
        large for the Recycle Bin of Windows. Returns their number and, if this drive has no Trash, the
        folder they are in instead. Raises OSError if none could be moved.
        """
        entries = dict(self._trash_entries())
        parts: list[list[tuple[str, str]]] = []
        size = 0
        for entry_id in dict.fromkeys(entry_ids):
            if (meta := entries.get(entry_id)) is None:
                continue
            file = meta.get("trash_file") or meta["file"]
            with contextlib.suppress(OSError):
                size += (more := (self.trash / file).stat().st_size)
                if not parts or size > platform_support.RECYCLE_MAX_BYTES * 0.9:
                    parts.append([])
                    size = more
                parts[-1].append((entry_id, file))
        gone, beside = 0, None
        for part in parts:
            folder = unique_target(self.trash, name)
            files = [f for entry_id, file in part for f in (file, f"{entry_id}.json")]
            moved: list[str] = []
            try:
                folder.mkdir()
                for file in files:
                    platform_support.rename(self.trash / file, folder / file)
                    moved.append(file)
                target = platform_support.move_to_trash(folder)
            except OSError:
                for file in moved:
                    with contextlib.suppress(OSError):
                        os.replace(folder / file, self.trash / file)
                with contextlib.suppress(OSError):
                    folder.rmdir()
                if not gone:
                    raise
                log.exception("Some images could not go to the Trash of the computer")
                break
            if target is not None and target.parent == self.trash / ".trash":
                beside = target.parent
            gone += len(part)
            for _, file in part:
                with contextlib.suppress(OSError):
                    (self.trash_thumbs / _thumb_name(file)).unlink(missing_ok=True)
        self._trash_cache = None
        return gone, beside

    # Deadline with notice. `.auto-delete.json` in the Trash remembers per entry when the notice
    # came ("noticed") and when the person chose to keep it ("kept": the deadline starts over then).
    # A lost or damaged file only means that the notice comes again.
    def _load_deadlines(self) -> dict[str, dict[str, str]]:
        if self._deadlines is None:
            data = read_json(self.trash / TRASH_DEADLINES)
            self._deadlines = {
                key: {k: v for k, v in part.items() if isinstance(v, str)}
                if isinstance(data, dict) and isinstance(part := data.get(key), dict) else {}
                for key in ("noticed", "kept")
            }
        return self._deadlines

    def _save_deadlines(self, state: dict[str, dict[str, str]]) -> None:
        write_json(self.trash / TRASH_DEADLINES, state)
        self._deadlines = state

    def _deadline_of(self, entry_id: str, meta: dict[str, Any], days: int) -> tuple[datetime, datetime | None] | None:
        """(when it may go, when the notice came); None without a readable date."""
        state = self._load_deadlines()
        since = parse_time(meta.get("trashed_at"))
        if since is None:
            return None
        kept = parse_time(state["kept"].get(entry_id))
        if kept is not None and kept > since:
            since = kept
        noticed = parse_time(state["noticed"].get(entry_id))
        if noticed is not None and noticed < since:
            noticed = None  # from an earlier stay in the Trash
        due = since + timedelta(days=days)
        return (max(due, noticed + TRASH_NOTICE) if noticed is not None else due), noticed

    def expire_trash(self, days: int, now: datetime | None = None) -> tuple[int, int]:
        """The deadline of the Trash: announce images a day ahead, delete only announced ones.

        An image that is overdue without a notice (Studio was closed for weeks) gets the notice
        first and a full day after it. Returns (newly announced, deleted)."""
        if days <= 0:
            return 0, 0
        current = now or datetime.now(timezone.utc)
        with self._deadline_lock:
            entries = list(self._trash_entries())
            state = self._load_deadlines()
            known = {entry_id for entry_id, _ in entries}
            new = {key: {i: at for i, at in part.items() if i in known} for key, part in state.items()}
            gone, announced = [], 0
            for entry_id, meta in entries:
                deadline = self._deadline_of(entry_id, meta, days)
                if deadline is None or deadline[0] - TRASH_NOTICE > current:
                    new["noticed"].pop(entry_id, None)  # not due (any more): a longer deadline, or kept
                elif deadline[1] is None:
                    new["noticed"][entry_id] = current.isoformat()
                    announced += 1
                elif deadline[0] <= current:
                    gone.append((entry_id, meta))
            if new != state:
                self._save_deadlines(new)  # first the notice: without it nothing is deleted later
            return announced, self._delete_for_good(gone)

    def trash_due(self, days: int | None) -> dict[str, Any] | None:
        """Announced images: how many, and when the first of them goes. For the notice on the page."""
        if not days:
            return None
        with self._deadline_lock:
            noticed = self._load_deadlines()["noticed"]
            if not noticed:
                return None
            due = [d[0] for entry_id, meta in self._trash_entries()
                   if entry_id in noticed and (d := self._deadline_of(entry_id, meta, days)) and d[1] is not None]
        return {"count": len(due), "at": min(due).isoformat(), "days": days} if due else None

    def keep_trash(self, now: datetime | None = None) -> int:
        """Keep the announced images: their deadline starts over. Returns their number."""
        at = (now or datetime.now(timezone.utc)).isoformat()
        with self._deadline_lock:
            state = self._load_deadlines()
            kept = dict.fromkeys(state["noticed"], at)
            if kept:
                self._save_deadlines({"noticed": {}, "kept": {**state["kept"], **kept}})
            return len(kept)

    @property
    def trash_thumbs(self) -> Path:
        return self.thumbs / "papierkorb"

    def trash_media_path(self, filename: str) -> Path | None:
        if not filename or not MEDIA_RE.match(filename):
            return None
        base = self.trash.resolve()
        path = (base / filename).resolve()
        if path.parent != base or not path.is_file():
            return None
        return path

    def max_sheet_number(self) -> int:
        """Highest sheet number in the gallery and the Trash (from the file names)."""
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

    # ---- Previews -------------------------------------------------------
    def thumb_path(self, filename: str, trash: bool = False) -> Path | None:
        """Preview (WebP, max. 512 px) of an image in the images folder (or in the Trash).

        Created on first request and cached in the previews folder. None if the image
        does not exist. If it cannot be decoded or is too large for that, the original comes back.
        """
        source = self.trash_media_path(filename) if trash else self.media_path(filename)
        if source is None:
            return None
        folder = self.trash_thumbs if trash else self.thumbs
        target = folder / _thumb_name(filename)
        try:
            if target.is_file() and target.stat().st_mtime_ns >= source.stat().st_mtime_ns:
                return target
        except OSError:
            pass
        tmp = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
        try:
            from PIL import Image

            folder.mkdir(parents=True, exist_ok=True)
            with Image.open(source, formats=PICTURE_FORMATS) as im:
                pixels = im.width * im.height
                if pixels > PHOTO_MAX_PIXELS:
                    return source
                with self._large if pixels > LARGE_PIXELS else contextlib.nullcontext():
                    im.thumbnail((THUMB_SIZE, THUMB_SIZE))
                    out = im if im.mode in ("RGB", "RGBA") else im.convert("RGBA" if "A" in im.getbands() else "RGB")
                out.save(tmp, "WEBP", quality=80, method=4)
            os.replace(tmp, target)
            return target
        except Exception:  # noqa: BLE001 - broken image: serve the original
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return source


def _thumb_name(filename: str) -> str:
    return f"{os.path.splitext(filename)[0]}.webp"


def parse_time(value: Any) -> datetime | None:
    """ISO time from the metadata (with "Z" or a time zone); without a zone UTC applies."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
