"""Image descriptions when idle: a short description and keywords per gallery image.

With them the gallery search finds images in the UI language ("dog on the beach",
"Hund am Strand") although the prompt was English. The description is written in the UI
language at the time of describing. The helper model Qwen3.5 4B writes it; it brings its
own image encoder (`helper_worker --sehen`, ~3.4 GB, own process). Qwen3.6 stays
untouched for this: it would need 23 GB and the workbench.

Rules (see `idle.py`): only when idle, never through the workbench, one image per
step, stop after the next token as soon as Studio is needed again. Can be paused with the
setting `bilder_beschreiben`. Upscaled images take over the description of their source
image without asking the model.

The model sees a reduced JPEG copy (1024 px, without metadata) in a private work folder;
it is deleted right afterwards. Status reasons come from the catalog (`describe.*`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import image_tools, i18n
from .helper import HelperError, HelperService
from .i18n import msg
from .idle import POLL_SECONDS, IdleGate, Waker, watch
from .visible_text import after_thinking

log = logging.getLogger("studio.describe")

DESCRIBE_SIDE = 1024
DESCRIBE_MAX_TOKENS = 220
DESCRIPTION_MAX_CHARS = 280
TAG_MAX_CHARS = 28
TAGS_MAX = 12
# an image may fail this often before Studio skips it in this run
MAX_FAILURES = 2
# everything described: look for new images this often
IDLE_RECHECK_SECONDS = 30.0
# The image model does not start: do not reload per image but less often (twice the pause
# per failure, at most LOAD_BACKOFF_MAX), give up after LOAD_FAILURES_MAX failures (until
# the next start of Studio or until you switch the setting).
LOAD_BACKOFF_MAX = 600.0
LOAD_FAILURES_MAX = 3

i18n.register({
    "describe.load_failed": {"en": "The image model could not be started", "de": "Das Bildmodell ließ sich nicht starten"},
    "describe.skipped_one": {"en": "1 image could not be described", "de": "1 Bild ließ sich nicht beschreiben"},
    "describe.skipped": {"en": "{n} images could not be described", "de": "{n} Bilder ließen sich nicht beschreiben"},
    "describe.indexing": {"en": "Your folders are being read", "de": "Deine Ordner werden gelesen"},
    "describe.one_failed": {"en": "An image could not be described", "de": "Ein Bild ließ sich nicht beschreiben"},
    "describe.file_missing": {"en": "Image file missing", "de": "Bilddatei fehlt"},
})
# German text (kept for callers that import it); the status uses the current language
LOAD_FAILED_REASON = msg("describe.load_failed", "de")


class ImageMissing(Exception):
    """The image file is missing (not an error of the model)."""

i18n.register({
    "prompt.describe.system": {
        "en": (
            "You describe images for search in a private image gallery. Reply only with a "
            "JSON object, no preface: {\"beschreibung\": \"…\", \"tags\": [\"…\"]}. "
            "beschreibung: one or two factual English sentences, at most 220 characters: what is "
            "visible, place, light, style. Readable text in the image verbatim in quotes. "
            "tags: 5 to 10 English keywords in lower case: objects, people, animals, place, "
            "colors, style. Describe only what is really visible."
        ),
        "de": (
            "Du beschreibst Bilder für die Suche in einer privaten Bildergalerie. Antworte nur mit einem "
            "JSON-Objekt, ohne Vorrede: {\"beschreibung\": \"…\", \"tags\": [\"…\"]}. "
            "beschreibung: ein oder zwei sachliche deutsche Sätze, höchstens 220 Zeichen: was zu sehen ist, "
            "Ort, Licht, Stil. Lesbare Schrift im Bild wörtlich in Anführungszeichen. "
            "tags: 5 bis 10 deutsche Schlagwörter in Kleinbuchstaben: Gegenstände, Personen, Tiere, Ort, "
            "Farben, Stil. Beschreibe nur, was wirklich zu sehen ist."
        ),
    },
    "prompt.describe.user": {"en": "Describe this image.{hint}", "de": "Beschreib dieses Bild.{hint}"},
    "prompt.describe.hint": {
        "en": " For orientation, this was the image prompt: “{prompt}”",
        "de": " Zur Orientierung, so lautete der Bild-Prompt: „{prompt}“",
    },
})
# German prompt (kept for callers that import it); describe_messages follows the language setting
DESCRIBE_SYSTEM = i18n.msg("prompt.describe.system", "de")


def describe_messages(meta: dict[str, Any], image_path: str, lang: str | None = None) -> list[dict[str, Any]]:
    """Description and tags in the UI language at the time of describing (JSON keys stay German)."""
    prompt = " ".join(str(meta.get("prompt_raw") or meta.get("prompt") or "").split())[:600]
    hint = i18n.msg("prompt.describe.hint", lang, prompt=prompt) if prompt else ""
    return [
        {"role": "system", "content": i18n.msg("prompt.describe.system", lang)},
        {"role": "user", "content": i18n.msg("prompt.describe.user", lang, hint=hint), "images": [image_path]},
    ]


# What the prompt asks for. Small models sometimes answer with these names instead of what they stand for.
LABELS = frozenset("""
    motiv motive hauptmotiv gegenstand gegenstände objekt objekte ort orte schauplatz umgebung farbe farben stil stile kunststil
    stimmung beleuchtung lichtstimmung hintergrund vordergrund beschreibung schlagwort schlagwörter stichwort stichwörter kategorie
    kategorien
    subject subjects object objects place places location locations setting color colors colour colours style styles mood lighting
    background foreground description keyword keywords category categories tags
""".split())
# These can also be true of a picture ("tag" is German for day). They only go when the model repeated the whole list.
KINDS = frozenset("person personen mensch menschen tier tiere licht text people persons animal animals light tag".split())
# "Personen: keine": there is nothing of the kind in the picture
NOTHING = frozenset("kein keine keiner keines nichts niemand none nothing nobody n/a".split())


def _clean_tags(raw: Any) -> list[str]:
    """The keywords in one entry: usually one, behind the name of a category a list ("Farben: rot, blau")."""
    if not isinstance(raw, str):
        return []
    entries = [raw]
    name, colon, rest = raw.replace("#", " ").partition(":")
    if colon and name.strip(" \"'„“”«»*").lower() in LABELS | KINDS:
        entries = re.split(r"[,;]", rest) if rest.strip(" *") else [name]
    cleaned = (" ".join(entry.replace("#", " ").split()).strip(" .,;:!?\"'„“”«»*").lower() for entry in entries)
    return [t for t in cleaned if t and len(t) <= TAG_MAX_CHARS and t not in NOTHING]


def _clean_description(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    d = " ".join(raw.split()).strip().strip("\"'„“”«»").strip()
    if len(d) < 8:
        return None
    if len(d) > DESCRIPTION_MAX_CHARS:
        cut = d[:DESCRIPTION_MAX_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        d = cut[: end + 1] if end > 60 else cut.rstrip() + " …"
    return d


def parse_description(text: str) -> tuple[str, list[str]] | None:
    """JSON from the model's answer; as a fallback "beschreibung: …" and "tags: …" lines.

    None if nothing usable is in it (then the image is tried again later).
    """
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", after_thinking(text or "").strip(), flags=re.IGNORECASE)
    desc: str | None = None
    tags_raw: Any = None
    start, end = raw.find("{"), raw.rfind("}")
    if 0 <= start < end:
        try:
            data = json.loads(raw[start : end + 1])
        except ValueError:
            data = None
        if isinstance(data, dict):
            desc = _clean_description(data.get("beschreibung") or data.get("description"))
            tags_raw = data.get("tags") or data.get("schlagwoerter") or data.get("schlagwörter")
    if desc is None:
        m = re.search(r"beschreibung\s*[:=]\s*(.+)", raw, re.IGNORECASE)
        if m:
            desc = _clean_description(m.group(1))
        t = re.search(r"tags\s*[:=]\s*(.+)", raw, re.IGNORECASE)
        if t:
            tags_raw = re.split(r"[,;]", t.group(1))
    if desc is None:
        return None
    if isinstance(tags_raw, str):
        tags_raw = re.split(r"[,;]", tags_raw)
    found = [tag for entry in (tags_raw if isinstance(tags_raw, list) else []) for tag in _clean_tags(entry)]
    names = LABELS | KINDS if len(LABELS.intersection(found)) > 1 else LABELS
    return desc, list(dict.fromkeys(tag for tag in found if tag not in names))[:TAGS_MAX]


def clean_work_dir(work_dir: Path) -> int:
    """Leftovers of an interrupted run (crash, hard stop): remove the reduced copies."""
    removed = 0
    if not work_dir.is_dir():
        return 0
    for path in work_dir.glob("beschreiben-*.jpg"):
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def _prepare_image(source: Path, target: Path) -> None:
    """Reduced JPEG copy without metadata (0600) for the model."""
    jpeg, _w, _h = image_tools.normalize_photo(source.read_bytes(), max_side=DESCRIBE_SIDE, out_format="JPEG")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(jpeg)


class Describer:
    """Background loop: describes one image after the other while Studio is idle."""

    def __init__(
        self,
        service: HelperService | None,
        images: Any,
        *,
        gate: IdleGate,
        slot: asyncio.Lock,
        enabled: Callable[[], bool],
        memory_gate: Callable[[], str | None] | None = None,
        work_dir: Path,
        on_change: Callable[[], None] | None = None,
        on_image: Callable[[dict[str, Any]], None] | None = None,
        poll_seconds: float = POLL_SECONDS,
        yields: Callable[[bool], bool] = lambda at_once: False,
    ) -> None:
        """`yields`: do the folders go first (`Wissen.goes_first`)?"""
        self.yields = yields
        self.service = service
        self.images = images
        self.gate = gate
        self.slot = slot
        self.enabled = enabled
        self.memory_gate = memory_gate
        self.work_dir = work_dir
        self.on_change = on_change
        self.on_image = on_image
        self.poll_seconds = poll_seconds
        self.state = "fehlt" if service is None else "wartet"
        self.reason: str | None = None
        self.current: str | None = None
        self.failures: dict[str, int] = {}
        # failed starts of the image model in a row (they do not count against an image)
        self.load_failures = 0
        self.waker = Waker()

    @property
    def available(self) -> bool:
        return self.service is not None and self.service.available

    def wake(self) -> None:
        # woken (setting switched, for example): try an image model that was given up again
        if self.load_failures >= LOAD_FAILURES_MAX:
            self.load_failures = 0
        self.waker.wake()

    def _set(self, state: str, reason: str | None = None, current: str | None = None) -> None:
        if (state, reason, current) != (self.state, self.reason, self.current):
            self.state, self.reason, self.current = state, reason, current
            if self.on_change:
                try:
                    self.on_change()
                except Exception:  # noqa: BLE001
                    log.exception("Status update of the image descriptions failed")

    def view(self) -> dict[str, Any]:
        done, total = self.images.description_counts()
        return {
            "available": self.available,
            "enabled": bool(self.enabled()),
            "state": self.state,
            "reason": self.reason,
            "current": self.current,
            "described": done,
            "total": total,
            "model": self.service.name if self.service is not None else None,
        }

    def _busy(self) -> str | None:
        """Why the image that is being described has to wait."""
        return self.gate.busy_reason() or (msg("describe.indexing") if self.yields(True) else None)

    def _skip(self) -> set[str]:
        return {i for i, n in self.failures.items() if n >= MAX_FAILURES}

    async def run(self) -> None:
        while True:
            pause = await self.step()
            # None: until someone wakes us (setting, new folder …); 0: go on right away
            await self.waker.wait(pause)

    async def step(self) -> float | None:
        """One step of the loop. Returns how long to wait afterwards (None = until woken)."""
        if not self.available:
            self._set("fehlt")
            return None
        if not self.enabled():
            self._set("aus")
            return None
        if self.load_failures >= LOAD_FAILURES_MAX:
            self._set("fehlt", msg("describe.load_failed"))
            return None
        skip = self._skip()
        todo = self.images.undescribed(skip)
        if not todo:
            # name skipped images honestly instead of "done" without a note
            left = len(self.images.undescribed(set())) if skip else 0
            reason = None
            if left:
                reason = msg("describe.skipped_one") if left == 1 else msg("describe.skipped", n=left)
            self._set("fertig", reason)
            return IDLE_RECHECK_SECONDS
        reason = self.gate.reason()
        if reason:
            self._set("wartet", reason)
            return self.poll_seconds
        if self.slot.locked() or self.yields(False):
            # the other idle work (folder index) is computing right now, or waits for the slot: afterwards
            self._set("wartet", msg("describe.indexing"))
            return self.poll_seconds
        async with self.slot:
            if self.memory_gate is not None and not self.service.loaded:  # type: ignore[union-attr]
                blocked = await asyncio.to_thread(self.memory_gate)
                if blocked:
                    self._set("wartet", blocked)
                    return self.poll_seconds
            if self.gate.busy_reason():
                return 0.0
            image_id = todo[0]
            meta = self.images.get(image_id)
            if meta is None:
                return 0.0
            self._set("arbeitet", None, meta.get("sheet"))
            assert self.service is not None
            started = time.monotonic()
            try:
                if not self.service.loaded and not self._copies_source(meta):
                    # start the model first: if that fails, it is not the image's fault
                    try:
                        await self.service.call("load")
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        self.load_failures += 1
                        log.warning("Image model for descriptions does not start (%d×): %s", self.load_failures, exc)
                        if self.load_failures >= LOAD_FAILURES_MAX:
                            self._set("fehlt", msg("describe.load_failed"))
                            return None
                        self._set("wartet", msg("describe.load_failed"))
                        return min(LOAD_BACKOFF_MAX, self.poll_seconds * 6 * 2 ** (self.load_failures - 1))
                    self.load_failures = 0
                saved = await self.describe(meta)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - describing is optional
                if isinstance(exc, HelperError) and not self.service.loaded:
                    # the model quit meanwhile (crash, time limit): not an error of the image
                    self.load_failures += 1
                    log.warning("Image model for descriptions quit (%d×): %s", self.load_failures, type(exc).__name__)
                    if self.load_failures >= LOAD_FAILURES_MAX:
                        self._set("fehlt", msg("describe.load_failed"))
                        return None
                    self._set("wartet", msg("describe.load_failed"))
                    return min(LOAD_BACKOFF_MAX, self.poll_seconds * 6 * 2 ** (self.load_failures - 1))
                self.failures[image_id] = self.failures.get(image_id, 0) + 1
                log.warning("Image description for %s failed: %s", meta.get("sheet"), type(exc).__name__)
                self._set("wartet", msg("describe.one_failed"))
                return self.poll_seconds
            finally:
                # idle duty cycle: a short pause after a minute of GPU work (fanless Air)
                self.gate.worked(time.monotonic() - started)
            if saved is None:
                # stopped (Studio is needed): again later
                self._set("wartet", self._busy() or msg("idle.short_pause"))
                return self.poll_seconds
            if saved is False:
                self.failures[image_id] = self.failures.get(image_id, 0) + 1
                return 0.0
            self._set("arbeitet", None, None)
            return 0.0

    def _source_with_description(self, meta: dict[str, Any]) -> dict[str, Any] | None:
        src = self.images.get(str(meta.get("source_image_id") or "")) if meta.get("art") == "hochskalieren" else None
        return src if src is not None and src.get("beschreibung") else None

    def _copies_source(self, meta: dict[str, Any]) -> bool:
        return self._source_with_description(meta) is not None

    async def describe(self, meta: dict[str, Any]) -> dict[str, Any] | bool | None:
        """Describe one image. dict = saved, False = unusable answer, None = stopped."""
        image_id = str(meta["id"])
        # upscaled: the same subject as the source image, no model needed
        src = self._source_with_description(meta)
        if src is not None:
            return self._save(image_id, src["beschreibung"], list(src.get("tags") or []), src.get("beschreibung_modell"))
        path = self.images.media_path(str(meta.get("file") or ""))
        if path is None:
            raise ImageMissing(msg("describe.file_missing"))
        assert self.service is not None
        self.work_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.work_dir / f"beschreiben-{secrets.token_hex(6)}.jpg"
        stop = threading.Event()
        try:
            await asyncio.to_thread(_prepare_image, path, tmp)
            result: dict[str, Any] = {}
            async with watch(self._busy, stop):
                async for kind, item in self.service.stream(describe_messages(meta, str(tmp)), DESCRIBE_MAX_TOKENS, stop):
                    if kind == "done":
                        result = item
        finally:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass
        # only discard if the model really stopped: if the stop came after the finished answer
        # (a chat sent in the same half second, for example), it stays.
        if not result or result.get("stopped"):
            return None
        parsed = parse_description(str(result.get("text") or ""))
        if parsed is None:
            log.info("Image description for %s discarded (no JSON)", meta.get("sheet"))
            return False
        return self._save(image_id, parsed[0], parsed[1], self.service.name)

    def _save(self, image_id: str, desc: str, tags: list[str], model: str | None) -> dict[str, Any] | bool:
        saved = self.images.annotate(image_id, beschreibung=desc, tags=tags, model=model)
        if saved is None:
            return False
        if self.on_image is not None:
            try:
                self.on_image(saved)
            except Exception:  # noqa: BLE001
                log.exception("Gallery event after the description failed")
        return saved
