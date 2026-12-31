"""Storyboard: Qwen plans a shot list from a story, you edit it, then all shots go
into a contact sheet as drafts.

Qwen plans everything in one run (one load, one answer as JSON), so the model does
not load back and forth between planning and rendering. Rendering starts only when
you press "Render all"; then Qwen is unloaded for the drafts.

Storage: `storyboards/<id>.json` in the data folder (folder 0700, files 0600);
deleted storyboards move to `storyboards/papierkorb/`.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import shutil
from pathlib import Path
from typing import Any

from . import i18n
from .i18n import msg
from .storage import filled, fitting, name_damaged, now_iso, read_json, unique_target, write_json

log = logging.getLogger("studio.storyboard")

ID_RE = re.compile(r"^sb-[0-9a-f]{12}$")
SHOT_ID_RE = re.compile(r"^s-[0-9a-f]{8}$")

MIN_SHOTS = 2
MAX_SHOTS = 12
DEFAULT_SHOTS = 6
STORY_MAX = 6000
TITLE_MAX = 80
SHOT_TITLE_MAX = 60
SHOT_TEXT_MAX = 300
PROMPT_MAX = 2000
STYLE_MAX = 300
# Answer length for planning: 12 shots × ~150 tokens plus the frame
PLAN_MAX_TOKENS = 4096
MAX_STORYBOARDS = 200

# Formats (keys from engine.SIZES) a storyboard offers
FORMATS = ("breit", "quer", "quadrat", "hoch", "story", "kino")
FORMAT_WORDS = {
    "breit": "wide 16:9 frame",
    "quer": "landscape 4:3 frame",
    "quadrat": "square frame",
    "hoch": "portrait 3:4 frame",
    "story": "tall 9:16 frame",
    "kino": "cinematic 21:9 frame",
}
SEED_MODES = ("gleich", "zufall")

# States of a storyboard
PLANNING = "plant"
READY = "bereit"
FAILED = "fehler"

# What a stored storyboard may hold (a restored backup can bring any other kind), and what every reader relies on
_SHOT = {**dict.fromkeys(("id", "titel", "beschreibung", "prompt", "job_id", "image_id", "sheet", "state", "error"), str), "seed": (int, float)}
_BOARD = {**dict.fromkeys(("titel", "geschichte", "stil", "format", "seed_modus", "state", "error", "created_at", "updated_at",
                           "gerendert_at"), str),
          "anzahl": int, "seed": (int, float), "shots": [_SHOT]}
_BOARD_NEEDS = {"titel": "", "geschichte": "", "stil": "", "format": "breit", "seed_modus": "gleich", "state": READY,
                "created_at": "", "updated_at": "", "seed": 0}
_SHOT_NEEDS = {"titel": "", "beschreibung": "", "prompt": ""}

i18n.register({
    # Planning prompt: title and shot texts are shown in the UI, so they come in the UI
    # language; the image prompts stay English (the image model reads English best).
    # parse_plan reads both key spellings (titel/title, beschreibung/description).
    "prompt.storyboard.system": {
        "en": "You are a storyboard artist for the image model Qwen Image 2.1. You break a story down into "
              "single shots that tell the story when read one after another. "
              "Reply only with a JSON object, without an introduction, without Markdown, in exactly this form:\n"
              '{"title": "short English title", "shots": [{"title": "2 to 5 English words", '
              '"description": "one English sentence: what you see", "prompt": "English image prompt"}]}\n'
              "Rules for every prompt: 40 to 90 words, readable on its own (the image model does not know "
              "the other shots). Describe every character in every shot again with the same features (age, "
              "hair, clothes) and every place with the same details, so that the images fit together. Name "
              "the camera shot (wide shot, medium shot, close-up …), light and mood. Vary the shots. Text in "
              "the image stands word for word in double quotes. Characters written as @Name in the story go "
              "into the prompt exactly like that, with the @. Do not invent any @ names yourself.",
        "de": "Du bist Storyboard-Zeichner für das Bildmodell Qwen Image 2.1. Du zerlegst eine Geschichte in "
              "einzelne Einstellungen (Shots), die nacheinander gelesen die Geschichte erzählen. "
              "Antworte ausschließlich mit einem JSON-Objekt, ohne Einleitung, ohne Markdown, in genau dieser Form:\n"
              '{"titel": "kurzer deutscher Titel", "shots": [{"titel": "2 bis 5 Wörter Deutsch", '
              '"beschreibung": "ein deutscher Satz: was man sieht", "prompt": "English image prompt"}]}\n'
              "Regeln für jeden englischen prompt: 40 bis 90 Wörter, vollständig für sich lesbar (das Bildmodell "
              "kennt die anderen Shots nicht). Beschreibe jede Figur in jedem Shot wieder mit denselben Merkmalen "
              "(Alter, Haare, Kleidung) und jeden Ort mit denselben Details, damit die Bilder zusammenpassen. "
              "Nenne die Kameraeinstellung (wide shot, medium shot, close-up …), Licht und Stimmung. Wechsle die "
              "Einstellungen ab. Schrift im Bild steht wörtlich in doppelten Anführungszeichen. Figuren, die in der "
              "Geschichte mit @Name geschrieben sind, übernimmst du genau so mit @ in den prompt. Erfinde selbst "
              "keine @-Namen.",
    },
    "prompt.storyboard.count": {"en": "Plan exactly {n} shots for this story.", "de": "Plane genau {n} Shots für diese Geschichte."},
    "prompt.storyboard.format": {
        "en": "Image format: {format} – plan the framing for it.",
        "de": "Bildformat: {format} – plane die Bildausschnitte dafür.",
    },
    "prompt.storyboard.style": {
        "en": "Shared image style for all shots (work it into every prompt): {style}",
        "de": "Gemeinsamer Bildstil für alle Shots (in jeden prompt einarbeiten): {style}",
    },
    "prompt.storyboard.story": {"en": "Story:\n{story}", "de": "Geschichte:\n{story}"},
    # Errors (HTTP details, storyboard error)
    "storyboard.no_list": {
        "en": "The chat model did not write any readable scenes. Try “Plan again”.",
        "de": "Das Chatmodell hat keine lesbaren Szenen geschrieben. Versuch es mit „Neu planen“.",
    },
    "storyboard.no_shots": {
        "en": "The chat model did not describe any scenes. Try “Plan again”.",
        "de": "Das Chatmodell hat keine Szenen beschrieben. Versuch es mit „Neu planen“.",
    },
    "storyboard.story_needed": {"en": "Write down the story first.", "de": "Schreib zuerst die Geschichte auf."},
    "storyboard.story_too_long": {
        "en": "The story is too long (at most {max} characters).",
        "de": "Die Geschichte ist zu lang (höchstens {max} Zeichen).",
    },
    "storyboard.count_not_number": {"en": "The number of images is not a number.", "de": "Die Zahl der Bilder ist keine Zahl."},
    "storyboard.count_range": {
        "en": "A storyboard has {min} to {max} images.",
        "de": "Ein Storyboard hat {min} bis {max} Bilder.",
    },
    "storyboard.unknown_format": {"en": "Unknown format. Allowed: {allowed}.", "de": "Unbekanntes Format. Erlaubt: {allowed}."},
    "storyboard.seed_modes": {
        "en": "Start number: “gleich” (same) and “zufall” (random) are allowed.",
        "de": "Startzahl: erlaubt sind „gleich“ und „zufall“.",
    },
    "storyboard.too_many": {
        "en": "At most {max} storyboards. Delete an old one.",
        "de": "Höchstens {max} Storyboards. Lösch ein altes.",
    },
    "storyboard.planning_now": {
        "en": "This storyboard is being planned right now. Wait a moment or stop the planning.",
        "de": "Dieses Storyboard wird gerade geplant. Warte kurz oder stopp das Planen.",
    },
    "storyboard.title_empty": {"en": "The title is empty.", "de": "Der Titel ist leer."},
    "storyboard.shots_missing": {"en": "The scenes are missing.", "de": "Die Szenen fehlen."},
    "storyboard.too_many_shots": {"en": "At most {max} scenes.", "de": "Höchstens {max} Szenen."},
    "storyboard.shot_not_object": {"en": "A scene is not an object.", "de": "Eine Szene ist kein Objekt."},
    "storyboard.shot_needs_prompt": {"en": "Every scene needs a description of its image.", "de": "Jede Szene braucht eine Beschreibung ihres Bildes."},
})

# German prompt, kept for old imports; plan_messages() follows the language
PLAN_SYSTEM = i18n.msg("prompt.storyboard.system", "de")

# "@Name" as in vorlagen.MENTION_RE (characters), but not inside a word ("mail@home")
_MENTION_RE = re.compile(r"(?<![\w@])@([A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9_-]{0,31})")


def drop_invented_mentions(prompt: str, story: str) -> str:
    """An "@Ella" that Qwen invented itself becomes "Ella" (smoke test 2026-12-16).

    Only @ names that already appear with @ in the story stay character references.
    Otherwise an unknown "@Ella" would go to the image model word for word.
    """
    known = {m.lower() for m in _MENTION_RE.findall(story or "")}
    return _MENTION_RE.sub(lambda m: m.group(0) if m.group(1).lower() in known else m.group(1), prompt)


class StoryboardError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _line(text: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def plan_messages(sb: dict[str, Any], lang: str | None = None) -> list[dict[str, str]]:
    """Messages for Qwen: system rules plus story, number of shots, format and style.

    Titles and descriptions come back in `lang` (default: the current language).
    """
    n = int(sb.get("anzahl") or DEFAULT_SHOTS)
    parts = [
        msg("prompt.storyboard.count", lang, n=str(n)),
        msg("prompt.storyboard.format", lang, format=FORMAT_WORDS.get(str(sb.get("format")), "landscape frame")),
    ]
    if sb.get("stil"):
        parts.append(msg("prompt.storyboard.style", lang, style=sb["stil"]))
    parts.append(msg("prompt.storyboard.story", lang, story=sb.get("geschichte") or ""))
    return [{"role": "system", "content": msg("prompt.storyboard.system", lang)},
            {"role": "user", "content": "\n\n".join(parts)}]


def _json_candidates(text: str) -> list[str]:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```\s*$", "", t)
    out = [t]
    a, b = t.find("{"), t.rfind("}")
    if 0 <= a < b:
        out.append(t[a : b + 1])
    a, b = t.find("["), t.rfind("]")
    if 0 <= a < b:
        out.append(t[a : b + 1])
    return out


def parse_plan(text: str, story: str | None = None) -> tuple[str, list[dict[str, Any]]]:
    """Read Qwen's answer: (title, shots). ValueError if there is no shot list in it.

    With `story`: @ names Qwen invented lose their @ (`drop_invented_mentions`).
    """
    data: Any = None
    for candidate in _json_candidates(text or ""):
        try:
            data = json.loads(candidate)
            break
        except ValueError:
            continue
    if isinstance(data, list):
        data = {"shots": data}
    if not isinstance(data, dict) or not isinstance(data.get("shots"), list):
        raise ValueError(msg("storyboard.no_list"))
    shots: list[dict[str, Any]] = []
    for item in data["shots"]:
        if not isinstance(item, dict):
            continue
        prompt = _line(item.get("prompt"), PROMPT_MAX)
        if not prompt:
            continue
        if story is not None:
            prompt = drop_invented_mentions(prompt, story)
        shots.append(new_shot(item.get("titel") or item.get("title"), item.get("beschreibung") or item.get("description"), prompt))
        if len(shots) >= MAX_SHOTS:
            break
    if not shots:
        raise ValueError(msg("storyboard.no_shots"))
    return _line(data.get("titel") or data.get("title"), TITLE_MAX), shots


def new_shot(titel: Any, beschreibung: Any, prompt: Any) -> dict[str, Any]:
    return {
        "id": "s-" + secrets.token_hex(4),
        "titel": _line(titel, SHOT_TITLE_MAX),
        "beschreibung": _line(beschreibung, SHOT_TEXT_MAX),
        "prompt": _line(prompt, PROMPT_MAX),
        "job_id": None,
        "image_id": None,
        "sheet": None,
        "state": None,
        "error": None,
    }


def shot_prompt(sb: dict[str, Any], shot: dict[str, Any]) -> str:
    """Prompt that is rendered: shot prompt plus the shared style (unless already in it)."""
    prompt = str(shot.get("prompt") or "").strip()
    stil = str(sb.get("stil") or "").strip()
    if stil and stil.casefold() not in prompt.casefold():
        prompt = f"{prompt.rstrip('. ')}. {stil}"
    return prompt[:PROMPT_MAX]


class StoryboardStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.trash = root / "papierkorb"

    def _ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)

    def _path(self, sb_id: str) -> Path | None:
        if not ID_RE.match(sb_id or ""):
            return None
        return self.root / f"{sb_id}.json"

    def get(self, sb_id: str) -> dict[str, Any] | None:
        path = self._path(sb_id)
        if path is None:
            return None
        data = fitting(read_json(path), _BOARD)
        if data is None or data.get("id") != sb_id or data.get("shots") is None:
            return None
        data = filled(data, _BOARD_NEEDS)
        if not MIN_SHOTS <= (data.get("anzahl") or 0) <= MAX_SHOTS:
            data["anzahl"] = DEFAULT_SHOTS
        data["shots"] = [filled(shot, _SHOT_NEEDS) for shot in data["shots"] if shot.get("id")]
        return data

    def list(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        out = []
        for path in self.root.glob("sb-*.json"):
            sb = self.get(path.stem)
            if sb is not None:
                out.append(sb)
            else:
                name_damaged(log, path)
        out.sort(key=lambda s: s["updated_at"], reverse=True)
        return out

    def _write(self, sb: dict[str, Any]) -> dict[str, Any]:
        self._ensure()
        path = self._path(sb["id"])
        assert path is not None
        sb["updated_at"] = now_iso()
        write_json(path, sb, mode=0o600)
        return sb

    def save(self, sb: dict[str, Any]) -> dict[str, Any]:
        return self._write(sb)

    @staticmethod
    def check_input(data: dict[str, Any], partial: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "geschichte" in data or not partial:
            story = str(data.get("geschichte") or "").strip()
            if not story:
                raise StoryboardError(422, msg("storyboard.story_needed"))
            if len(story) > STORY_MAX:
                raise StoryboardError(422, msg("storyboard.story_too_long", max=str(STORY_MAX)))
            out["geschichte"] = story
        if "anzahl" in data or not partial:
            try:
                n = int(data.get("anzahl") if data.get("anzahl") is not None else DEFAULT_SHOTS)
            except (TypeError, ValueError):
                raise StoryboardError(422, msg("storyboard.count_not_number")) from None
            if not MIN_SHOTS <= n <= MAX_SHOTS:
                raise StoryboardError(422, msg("storyboard.count_range", min=str(MIN_SHOTS), max=str(MAX_SHOTS)))
            out["anzahl"] = n
        if "format" in data or not partial:
            fmt = str(data.get("format") or "breit")
            if fmt not in FORMATS:
                raise StoryboardError(422, msg("storyboard.unknown_format", allowed=", ".join(FORMATS)))
            out["format"] = fmt
        if "stil" in data or not partial:
            out["stil"] = _line(data.get("stil"), STYLE_MAX)
        if "titel" in data:
            out["titel"] = _line(data.get("titel"), TITLE_MAX)
        if "seed_modus" in data or not partial:
            mode = str(data.get("seed_modus") or "gleich")
            if mode not in SEED_MODES:
                raise StoryboardError(422, msg("storyboard.seed_modes"))
            out["seed_modus"] = mode
        return out

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        fields = self.check_input(data)
        if len(self.list()) >= MAX_STORYBOARDS:
            raise StoryboardError(409, msg("storyboard.too_many", max=str(MAX_STORYBOARDS)))
        sb = {
            "id": "sb-" + secrets.token_hex(6),
            "titel": fields.pop("titel", "") or _line(fields["geschichte"], 40),
            **fields,
            "seed": secrets.randbelow(2**32),
            "state": PLANNING,
            "error": None,
            "shots": [],
            "created_at": now_iso(),
            "gerendert_at": None,
        }
        return self._write(sb)

    def update(self, sb_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        sb = self.get(sb_id)
        if sb is None:
            return None
        sb.update(changes)
        return self._write(sb)

    def edit(self, sb_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
        """Edits by you: title, format, style, seed mode, shot list."""
        sb = self.get(sb_id)
        if sb is None:
            return None
        if sb.get("state") == PLANNING:
            raise StoryboardError(409, msg("storyboard.planning_now"))
        fields = self.check_input({k: v for k, v in data.items() if k != "shots"}, partial=True)
        if "titel" in fields and not fields["titel"]:
            raise StoryboardError(422, msg("storyboard.title_empty"))
        sb.update(fields)
        if "shots" in data and data["shots"] is not None:
            sb["shots"] = self._merge_shots(sb.get("shots") or [], data["shots"])
        return self._write(sb)

    @staticmethod
    def _merge_shots(old: list[dict[str, Any]], new: list[Any]) -> list[dict[str, Any]]:
        if not isinstance(new, list):
            raise StoryboardError(422, msg("storyboard.shots_missing"))
        if len(new) > MAX_SHOTS:
            raise StoryboardError(422, msg("storyboard.too_many_shots", max=str(MAX_SHOTS)))
        by_id = {s.get("id"): s for s in old}
        used: set[str] = set()
        out: list[dict[str, Any]] = []
        for item in new:
            if not isinstance(item, dict):
                raise StoryboardError(422, msg("storyboard.shot_not_object"))
            prompt = _line(item.get("prompt"), PROMPT_MAX)
            if not prompt:
                raise StoryboardError(422, msg("storyboard.shot_needs_prompt"))
            sid = item.get("id")
            prev = by_id.get(sid) if isinstance(sid, str) and SHOT_ID_RE.match(sid) and sid not in used else None
            # A duplicate id (e.g. from a race while saving) becomes a new shot:
            # two shots with the same id would mix up image, job and rendering
            shot = dict(prev) if prev else new_shot(None, None, prompt)
            used.add(shot["id"])
            shot.update(
                titel=_line(item.get("titel"), SHOT_TITLE_MAX),
                beschreibung=_line(item.get("beschreibung"), SHOT_TEXT_MAX),
                prompt=prompt,
            )
            out.append(shot)
        return out

    def delete(self, sb_id: str) -> bool:
        path = self._path(sb_id)
        if path is None or not path.exists():
            return False
        self.trash.mkdir(parents=True, exist_ok=True)
        self.trash.chmod(0o700)
        shutil.move(str(path), str(unique_target(self.trash, path.name)))
        return True

    def find_shot(self, sb: dict[str, Any], job_id: str) -> dict[str, Any] | None:
        return next((s for s in sb.get("shots") or [] if s.get("job_id") == job_id), None)
