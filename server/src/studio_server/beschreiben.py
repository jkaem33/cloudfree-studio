"""Bildbeschreibungen im Leerlauf: deutsche Kurzbeschreibung und Schlagwörter je Galerie-Bild.

Darüber findet die Galerie-Suche Bilder auch auf Deutsch („Hund am Strand“), obwohl der
Prompt englisch war. Es schreibt das Helfer-Modell Qwen3.5 4B, das einen eigenen Bild-
Encoder mitbringt (`helfer_worker --sehen`, ~3,4 GB, eigener Prozess). Qwen3.6 bleibt
dafür unangetastet: Es bräuchte 23 GB und die Werkbank.

Regeln (siehe `leerlauf.py`): nur im Leerlauf, nie über die Werkbank, ein Bild pro
Schritt, Stopp nach dem nächsten Token, sobald Studio wieder gebraucht wird. Pausierbar
über die Einstellung `bilder_beschreiben`. Hochskalierte Bilder übernehmen die
Beschreibung ihres Ausgangsbildes, ohne das Modell zu fragen.

Das Modell sieht eine verkleinerte JPEG-Kopie (1024 px, ohne Metadaten) in einem
privaten Arbeitsordner; sie wird gleich danach gelöscht.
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

from . import bildwerk
from .helfer import HelperError, HelperService
from .leerlauf import POLL_SECONDS, IdleGate, Waker, watch

log = logging.getLogger("studio.beschreiben")

DESCRIBE_SIDE = 1024
DESCRIBE_MAX_TOKENS = 220
DESCRIPTION_MAX_CHARS = 280
TAG_MAX_CHARS = 28
TAGS_MAX = 12
# So oft darf ein Bild scheitern, bevor Studio es in diesem Lauf auslässt
MAX_FAILURES = 2
# Alles beschrieben: so oft nach neuen Bildern sehen
IDLE_RECHECK_SECONDS = 30.0
# Das Bildmodell startet nicht: nicht pro Bild neu laden, sondern seltener (doppelt so lange
# Pause je Fehlschlag, höchstens LOAD_BACKOFF_MAX), nach LOAD_FAILURES_MAX Fehlschlägen aufgeben
# (bis zum nächsten Start von Studio oder bis du die Einstellung umschaltest).
LOAD_BACKOFF_MAX = 600.0
LOAD_FAILURES_MAX = 3
LOAD_FAILED_REASON = "Das Bildmodell ließ sich nicht starten"


class ImageMissing(Exception):
    """Die Bilddatei fehlt (kein Fehler des Modells)."""

DESCRIBE_SYSTEM = (
    "Du beschreibst Bilder für die Suche in einer privaten Bildergalerie. Antworte nur mit einem "
    "JSON-Objekt, ohne Vorrede: {\"beschreibung\": \"…\", \"tags\": [\"…\"]}. "
    "beschreibung: ein oder zwei sachliche deutsche Sätze, höchstens 220 Zeichen: was zu sehen ist, "
    "Ort, Licht, Stil. Lesbare Schrift im Bild wörtlich in Anführungszeichen. "
    "tags: 5 bis 10 deutsche Schlagwörter in Kleinbuchstaben: Gegenstände, Personen, Tiere, Ort, "
    "Farben, Stil. Beschreibe nur, was wirklich zu sehen ist."
)


def describe_messages(meta: dict[str, Any], image_path: str) -> list[dict[str, Any]]:
    prompt = " ".join(str(meta.get("prompt_raw") or meta.get("prompt") or "").split())[:600]
    hint = f" Zur Orientierung, so lautete der Bild-Prompt: „{prompt}“" if prompt else ""
    return [
        {"role": "system", "content": DESCRIBE_SYSTEM},
        {"role": "user", "content": f"Beschreib dieses Bild.{hint}", "images": [image_path]},
    ]


def _clean_tag(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    t = " ".join(raw.replace("#", " ").split()).strip(" .,;:!?\"'„“”«»").lower()
    if not t or len(t) > TAG_MAX_CHARS:
        return None
    return t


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
    """JSON aus der Antwort des Modells; zur Not „Beschreibung: …“ und „Tags: …“-Zeilen.

    None, wenn nichts Brauchbares darin steht (dann wird das Bild später erneut versucht).
    """
    raw = (text or "").strip()
    if "</think>" in raw:
        raw = raw.split("</think>", 1)[1]
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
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
    tags: list[str] = []
    for item in tags_raw if isinstance(tags_raw, list) else []:
        tag = _clean_tag(item)
        if tag and tag not in tags:
            tags.append(tag)
        if len(tags) >= TAGS_MAX:
            break
    return desc, tags


def clean_work_dir(work_dir: Path) -> int:
    """Reste eines abgebrochenen Laufs (Absturz, harter Abbruch): verkleinerte Kopien entfernen."""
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
    """Verkleinerte JPEG-Kopie ohne Metadaten (0600) für das Modell."""
    jpeg, _w, _h = bildwerk.normalize_photo(source.read_bytes(), max_side=DESCRIBE_SIDE, out_format="JPEG")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(jpeg)


class Describer:
    """Hintergrundschleife: beschreibt ein Bild nach dem anderen, solange Leerlauf ist."""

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
    ) -> None:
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
        # Fehlstarts des Bildmodells in Folge (zählen nicht gegen ein Bild)
        self.load_failures = 0
        self.waker = Waker()

    @property
    def available(self) -> bool:
        return self.service is not None and self.service.available

    def wake(self) -> None:
        # Geweckt (z. B. Einstellung umgeschaltet): ein aufgegebenes Bildmodell neu versuchen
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
                    log.exception("Statusmeldung der Bildbeschreibungen fehlgeschlagen")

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

    def _skip(self) -> set[str]:
        return {i for i, n in self.failures.items() if n >= MAX_FAILURES}

    async def run(self) -> None:
        while True:
            pause = await self.step()
            # None: bis jemand weckt (Einstellung, neuer Ordner …); 0: gleich weiter
            await self.waker.wait(pause)

    async def step(self) -> float | None:
        """Ein Schritt der Schleife. Gibt zurück, wie lange danach gewartet wird (None = bis geweckt)."""
        if not self.available:
            self._set("fehlt")
            return None
        if not self.enabled():
            self._set("aus")
            return None
        if self.load_failures >= LOAD_FAILURES_MAX:
            self._set("fehlt", LOAD_FAILED_REASON)
            return None
        skip = self._skip()
        todo = self.images.undescribed(skip)
        if not todo:
            # Ausgelassene Bilder ehrlich nennen, statt „fertig“ ohne Hinweis
            left = len(self.images.undescribed(set())) if skip else 0
            reason = None
            if left:
                reason = "1 Bild ließ sich nicht beschreiben" if left == 1 else f"{left} Bilder ließen sich nicht beschreiben"
            self._set("fertig", reason)
            return IDLE_RECHECK_SECONDS
        reason = self.gate.reason()
        if reason:
            self._set("wartet", reason)
            return self.poll_seconds
        if self.slot.locked():
            # die andere Leerlauf-Arbeit (Ordner-Index) rechnet gerade: danach
            self._set("wartet", "Ordner werden indiziert")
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
                    # Erst das Modell starten: Scheitert das, liegt es nicht am Bild
                    try:
                        await self.service.call("load")
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        self.load_failures += 1
                        log.warning("Bildmodell für die Beschreibungen startet nicht (%d×): %s", self.load_failures, exc)
                        if self.load_failures >= LOAD_FAILURES_MAX:
                            self._set("fehlt", LOAD_FAILED_REASON)
                            return None
                        self._set("wartet", LOAD_FAILED_REASON)
                        return min(LOAD_BACKOFF_MAX, self.poll_seconds * 6 * 2 ** (self.load_failures - 1))
                    self.load_failures = 0
                saved = await self.describe(meta)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - Beschreiben ist Kür
                if isinstance(exc, HelperError) and not self.service.loaded:
                    # Das Modell ist dabei ausgestiegen (Absturz, Zeitlimit): kein Fehler des Bildes
                    self.load_failures += 1
                    log.warning("Bildmodell für die Beschreibungen ausgestiegen (%d×): %s", self.load_failures, exc)
                    if self.load_failures >= LOAD_FAILURES_MAX:
                        self._set("fehlt", LOAD_FAILED_REASON)
                        return None
                    self._set("wartet", LOAD_FAILED_REASON)
                    return min(LOAD_BACKOFF_MAX, self.poll_seconds * 6 * 2 ** (self.load_failures - 1))
                self.failures[image_id] = self.failures.get(image_id, 0) + 1
                log.warning("Bildbeschreibung für %s fehlgeschlagen: %s", meta.get("sheet"), exc)
                self._set("wartet", "Ein Bild ließ sich nicht beschreiben")
                return self.poll_seconds
            finally:
                # Leerlauf-Takt: nach einer Minute GPU-Arbeit eine kurze Pause (lüfterloser Air)
                self.gate.worked(time.monotonic() - started)
            if saved is None:
                # gestoppt (Studio wird gebraucht): später erneut
                self._set("wartet", self.gate.busy_reason() or "Kurze Pause nach der letzten Arbeit")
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
        """Ein Bild beschreiben. dict = gespeichert, False = unbrauchbare Antwort, None = gestoppt."""
        image_id = str(meta["id"])
        # Hochskaliert: dasselbe Motiv wie das Ausgangsbild, kein Modell nötig
        src = self._source_with_description(meta)
        if src is not None:
            return self._save(image_id, src["beschreibung"], list(src.get("tags") or []), src.get("beschreibung_modell"))
        path = self.images.media_path(str(meta.get("file") or ""))
        if path is None:
            raise ImageMissing("Bilddatei fehlt")
        assert self.service is not None
        self.work_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.work_dir / f"beschreiben-{secrets.token_hex(6)}.jpg"
        stop = threading.Event()
        try:
            await asyncio.to_thread(_prepare_image, path, tmp)
            result: dict[str, Any] = {}
            async with watch(self.gate, stop):
                async for kind, item in self.service.stream(describe_messages(meta, str(tmp)), DESCRIBE_MAX_TOKENS, stop):
                    if kind == "done":
                        result = item
        finally:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass
        # Nur verwerfen, wenn das Modell wirklich abgebrochen hat: Kam der Stopp erst nach der
        # fertigen Antwort (z. B. Chat im selben halben Sekunde gesendet), bleibt sie.
        if not result or result.get("stopped"):
            return None
        parsed = parse_description(str(result.get("text") or ""))
        if parsed is None:
            log.info("Bildbeschreibung für %s verworfen (kein JSON)", meta.get("sheet"))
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
                log.exception("Galerie-Ereignis nach der Beschreibung fehlgeschlagen")
        return saved
