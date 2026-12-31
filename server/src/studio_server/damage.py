"""Damaged files: at the start Studio looks at everything it would otherwise begin anew or leave out, and says once in
plain words what is missing.

Nothing is deleted. The damaged file, or a copy of it, lies in `data/broken/` (legacy: `daten/defekt/`), and what stands
before the damage stays in use (`storage.load_or_set_aside`, `storage.mend`, `ChatStore._quarantine`). `notice` is what the
page shows until the person clicks "Got it" or two weeks are over.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import i18n, workspace_state
from .chats import display_title
from .i18n import msg
from .images import SHEET_IN_NAME_RE
from .storage import SEEN, load_or_set_aside, mend, name_damaged, readable_part, remember, set_aside_view

log = logging.getLogger("studio.damage")

NAMED = 3  # more things of one kind are only counted

i18n.register({
    "damage.settings": {"en": "Your settings could not be read. They are back to how they were at the start.",
                        "de": "Deine Einstellungen ließen sich nicht lesen. Sie stehen wieder auf Anfang."},
    "damage.settings.rescued": {"en": "Your settings could not be read completely. What was missing is back to how it was at the start.",
                                "de": "Deine Einstellungen ließen sich nicht ganz lesen. Was fehlte, steht wieder auf Anfang."},
    "damage.list": {"en": "Your {what} could not be read, so Studio started over with them.",
                    "de": "Deine {what} ließen sich nicht lesen, deshalb hat Studio damit neu angefangen."},
    "damage.list.rescued": {"en": "Your {what} could not be read completely. What was readable is still here, the rest is missing.",
                            "de": "Deine {what} ließen sich nicht ganz lesen. Was lesbar war, ist noch da, der Rest fehlt."},
    "damage.what.jobs": {"en": "orders in the image queue", "de": "Aufträge in der Bild-Warteschlange"},
    "damage.what.characters": {"en": "characters for images", "de": "Figuren für Bilder"},
    "damage.what.connections": {"en": "connected programs", "de": "verbundenen Programme"},
    "damage.what.knowledge_folders": {"en": "shared folders", "de": "freigegebenen Ordner"},
    "damage.what.backup_auto": {"en": "choices for the automatic backup", "de": "Angaben zur automatischen Sicherung"},
    "damage.what.model_state": {"en": "choices for the models", "de": "Angaben zu den Modellen"},
    "damage.what.projects": {"en": "projects", "de": "Projekte"},
    "damage.what.projects_trash": {"en": "deleted projects", "de": "gelöschten Projekte"},
    "damage.what.schedules": {"en": "schedules", "de": "Zeitpläne"},
    "damage.what.personas": {"en": "personas", "de": "Rollen"},
    "damage.what.notes": {"en": "notes", "de": "Notizen"},
    "damage.what.skills": {"en": "skills", "de": "Skills"},
    "damage.what.manners": {"en": "answer styles", "de": "Antwortstile"},
    "damage.what.workspace": {"en": "saved entries in the workspace and in begun messages",
                              "de": "gespeicherten Eingaben im Arbeitsbereich und in begonnenen Nachrichten"},
    "damage.what.hub_models": {"en": "models from the search", "de": "Modelle aus der Suche"},
    "damage.what.adapters": {"en": "own image styles", "de": "eigenen Bildstile"},
    "damage.file": {"en": "The file {file} could not be read, so Studio started a new one.",
                    "de": "Die Datei {file} ließ sich nicht lesen, deshalb hat Studio eine neue angefangen."},

    "damage.chats.named": {"en": "The chat “{name}”", "de": "Der Chat „{name}“"},
    "damage.chats.dated": {"en": "The chat “{name}” of {date}", "de": "Der Chat „{name}“ vom {date}"},
    "damage.chats.one": {"en": "A chat", "de": "Ein Chat"},
    "damage.chats.many": {"en": "{count} chats", "de": "{count} Chats"},
    "damage.storyboards.named": {"en": "The storyboard “{name}”", "de": "Das Storyboard „{name}“"},
    "damage.storyboards.one": {"en": "A storyboard", "de": "Ein Storyboard"},
    "damage.storyboards.many": {"en": "{count} storyboards", "de": "{count} Storyboards"},
    "damage.night_shift.named": {"en": "The night shift “{name}”", "de": "Die Nachtschicht „{name}“"},
    "damage.night_shift.one": {"en": "A night shift", "de": "Eine Nachtschicht"},
    "damage.night_shift.many": {"en": "{count} night shifts", "de": "{count} Nachtschichten"},
    "damage.videos.named": {"en": "The video “{name}”", "de": "Das Video „{name}“"},
    "damage.videos.one": {"en": "A video", "de": "Ein Video"},
    "damage.videos.many": {"en": "{count} videos", "de": "{count} Videos"},
    "damage.images.named": {"en": "The image {name}", "de": "Das Bild {name}"},
    "damage.images.one": {"en": "An image", "de": "Ein Bild"},
    "damage.images.many": {"en": "{count} images", "de": "{count} Bilder"},
    "damage.gone": {"en": "{what} could not be read and is missing from the list.", "de": "{what} ließ sich nicht lesen und fehlt in der Liste."},
    "damage.gone.many": {"en": "{what} could not be read and are missing from the list.",
                         "de": "{what} ließen sich nicht lesen und fehlen in der Liste."},
    "damage.cut": {"en": "{what} could not be read completely. What was readable is still here, the rest is missing.",
                   "de": "{what} ließ sich nicht ganz lesen. Was lesbar war, ist noch da, der Rest fehlt."},
    "damage.cut.many": {"en": "{what} could not be read completely. What was readable is still here, the rest is missing.",
                        "de": "{what} ließen sich nicht ganz lesen. Was lesbar war, ist noch da, der Rest fehlt."},
    "damage.media": {"en": "{what} is still here, but not all of the details could be read, such as the description.",
                     "de": "{what} ist noch da, aber die Angaben dazu ließen sich nicht ganz lesen, zum Beispiel die Beschreibung."},
    "damage.media.many": {"en": "{what} are still here, but not all of their details could be read, such as the descriptions.",
                          "de": "{what} sind noch da, aber die Angaben dazu ließen sich nicht ganz lesen, zum Beispiel die Beschreibungen."},
})


def _is(kind: type) -> Callable[[Any], bool]:
    return lambda data: isinstance(data, kind)


# Files that are one list or one set of choices. Their readers would take a damaged one for an empty one.
FILES: dict[str, Callable[[Any], bool]] = {
    **dict.fromkeys(("settings", "connections", "knowledge_folders", "backup_auto", "model_state", "personas", "notes", "skills",
                     "manners", "hub_models"), _is(dict)),
    **dict.fromkeys(("characters", "projects", "projects_trash", "schedules", "adapters"), _is(list)),
    "workspace": workspace_state.valid,
}
# Folders with a file for each thing, and the list that makes it one. Pictures, videos and chats are looked at by their stores.
THINGS = {"storyboards": ("sb-*.json", "shots"), "night_shift": ("ns-*.json", "entwuerfe")}


def look(settings: Any) -> None:
    """At the start, before anything opens the data."""
    for name, valid in FILES.items():
        path = settings.data_path(name)
        try:
            _, aside = load_or_set_aside(path, valid, settings.broken_dir)
        except OSError as exc:
            log.warning("%s cannot be read: %s", path.name, exc)
            continue
        if aside is not None:
            log.error("%s was damaged, see %s", path.name, aside)
    for name, (pattern, entries) in THINGS.items():
        for path in settings.data_path(name).glob(pattern):
            try:
                if mend(path, lambda data: isinstance(data, dict) and data.get("id") == path.stem  # noqa: B023 - used at once
                        and isinstance(data.get(entries), list), settings.broken_dir) is None:  # noqa: B023
                    name_damaged(log, path)
            except OSError as exc:
                log.warning("%s cannot be read: %s", path.name, exc)


def _kind(settings: Any, file: str) -> str | None:
    stem = Path(file).stem
    if stem.startswith("sb-"):
        return "storyboards"
    if stem.startswith("ns-"):
        return "night_shift"
    if re.fullmatch(r"[0-9a-f]{16}", stem):
        return "videos"
    if re.match(r"\d{8}-\d{6}", stem):
        return "images"
    return next((name for name in (*FILES, "jobs") if settings.data_path(name).stem == stem), None)


@lru_cache(maxsize=256)
def _read(copy: Path) -> dict[str, Any]:
    """What a damaged file says about itself. The copies never change."""
    try:
        data = readable_part(copy.read_bytes())
    except OSError:
        return {}
    return {key: data[key] for key in ("title", "titel", "updated_at", "created_at") if isinstance(data.get(key), str)} \
        if isinstance(data, dict) else {}


def _subject(kind: str, copy: Path) -> str:
    said = _read(copy)
    sheet = SHEET_IN_NAME_RE.search(copy.name)
    name = sheet and sheet[0] if kind == "images" else said.get("title") or said.get("titel")
    if not name:
        return msg(f"damage.{kind}.one")
    if kind == "chats":
        try:
            date = i18n.long_date(datetime.fromisoformat(said.get("updated_at") or said.get("created_at") or "").astimezone())
        except ValueError:
            pass
        else:
            return msg("damage.chats.dated", name=display_title(name), date=date)
        name = display_title(name)
    return msg(f"damage.{kind}.named", name=name)


def _found(studio: Any) -> list[dict[str, Any]]:
    settings = studio.settings
    return [*({**row, "kind": "chats"} for row in studio.chats.broken_view()),
            *({**row, "kind": _kind(settings, row["file"])}
              for row in set_aside_view(settings.broken_dir, settings.display_path(settings.broken_dir)))]


def texts(studio: Any, names: bool = True) -> list[str]:
    """One sentence for each thing that was damaged. Without `names`, nothing of the person stands in them."""
    settings = studio.settings
    groups: dict[tuple[str | None, bool], list[dict[str, Any]]] = {}
    for row in _found(studio):
        groups.setdefault((row["kind"], row["rescued"]), []).append(row)
    out = []
    for (kind, rescued), rows in groups.items():
        more = ".rescued" if rescued else ""
        if kind is None:
            out += [msg("damage.file", file=file) for file in dict.fromkeys(row["file"] for row in rows)]
        elif kind == "settings":
            out.append(msg("damage.settings" + more))
        elif kind in FILES or kind == "jobs":
            out.append(msg("damage.list" + more, what=msg(f"damage.what.{kind}")))
        else:
            sentence = "damage.gone" if not rescued else "damage.media" if kind in ("images", "videos") else "damage.cut"
            folder = settings.broken_dir / "chats" if kind == "chats" else settings.broken_dir
            subjects = {_subject(kind, folder / Path(row["copy"]).name) if names and row["copy"] else msg(f"damage.{kind}.one") for row in rows}
            if len(rows) == len(subjects) <= NAMED:
                out += [msg(sentence, what=subject) for subject in sorted(subjects)]
            else:
                out.append(msg(sentence + ".many", what=msg(f"damage.{kind}.many", count=len(rows))))
    return out


def notice(studio: Any) -> dict[str, Any] | None:
    said = texts(studio)
    return {"texts": said, "folder": studio.settings.display_path(studio.settings.broken_dir)} if said else None


def understood(studio: Any) -> None:
    """The person has read the notice. The files stay where they are."""
    names = [("chats/" if row["kind"] == "chats" else "") + Path(row["copy"]).name for row in _found(studio) if row["copy"]]
    if names:
        remember(studio.settings.broken_dir, names, SEEN)
    studio.publish_status()
