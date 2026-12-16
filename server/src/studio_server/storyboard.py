"""Storyboard: Qwen plant aus einer Geschichte eine Shotliste, du bearbeitest sie, dann
gehen alle Shots als Entwürfe in einen Kontaktbogen.

Qwen plant alles in einem Lauf (ein Ladevorgang, eine Antwort als JSON), damit das
Modell nicht zwischen Planen und Rendern hin und her lädt. Gerendert wird erst, wenn
du „Alle rendern“ drückst; dann wird Qwen für die Entwürfe entladen.

Ablage: `daten/storyboards/<id>.json` (Ordner 0700, Dateien 0600); gelöschte
Storyboards wandern nach `daten/storyboards/papierkorb/`.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
from pathlib import Path
from typing import Any

from .storage import now_iso, read_json, unique_target, write_json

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
# Antwortlänge fürs Planen: 12 Shots × ~150 Token plus Rahmen
PLAN_MAX_TOKENS = 4096
MAX_STORYBOARDS = 200

# Formate (Schlüssel aus engine.SIZES), die ein Storyboard anbietet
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

# Zustände eines Storyboards
PLANNING = "plant"
READY = "bereit"
FAILED = "fehler"

PLAN_SYSTEM = (
    "Du bist Storyboard-Zeichner für das Bildmodell Qwen Image 2.1. Du zerlegst eine Geschichte in "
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
    "keine @-Namen."
)

# „@Name“ wie in vorlagen.MENTION_RE (Figuren), aber nicht mitten im Wort („mail@home“)
_MENTION_RE = re.compile(r"(?<![\w@])@([A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9_-]{0,31})")


def drop_invented_mentions(prompt: str, story: str) -> str:
    """„@Ella“, das Qwen selbst erfunden hat, wird zu „Ella“ (Smoke-Test 16.12.).

    Nur @-Namen, die schon in der Geschichte mit @ stehen, bleiben Figuren-Verweise. Sonst
    ginge ein unbekanntes „@Ella“ wörtlich ans Bildmodell.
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


def plan_messages(sb: dict[str, Any]) -> list[dict[str, str]]:
    """Nachrichten für Qwen: Systemregeln plus Geschichte, Zahl der Shots, Format und Stil."""
    n = int(sb.get("anzahl") or DEFAULT_SHOTS)
    parts = [
        f"Plane genau {n} Shots für diese Geschichte.",
        f"Bildformat: {FORMAT_WORDS.get(str(sb.get('format')), 'landscape frame')} – plane die Bildausschnitte dafür.",
    ]
    if sb.get("stil"):
        parts.append(f"Gemeinsamer Bildstil für alle Shots (in jeden prompt einarbeiten): {sb['stil']}")
    parts.append(f"Geschichte:\n{sb.get('geschichte') or ''}")
    return [{"role": "system", "content": PLAN_SYSTEM}, {"role": "user", "content": "\n\n".join(parts)}]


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
    """Qwens Antwort lesen: (Titel, Shots). ValueError, wenn keine Shotliste darin steht.

    Mit `story`: selbst erfundene @-Namen verlieren ihr @ (`drop_invented_mentions`).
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
        raise ValueError("Qwen hat keine lesbare Shotliste geschrieben. Versuch es mit „Neu planen“.")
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
        raise ValueError("Qwen hat keine Shots mit Prompt geschrieben. Versuch es mit „Neu planen“.")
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
    """Prompt, der gerendert wird: Shot-Prompt plus gemeinsamer Stil (falls nicht schon drin)."""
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
        data = read_json(path)
        if not isinstance(data, dict) or data.get("id") != sb_id or not isinstance(data.get("shots"), list):
            return None
        return data

    def list(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        out = []
        for path in self.root.glob("sb-*.json"):
            sb = self.get(path.stem)
            if sb is not None:
                out.append(sb)
        out.sort(key=lambda s: s.get("updated_at") or "", reverse=True)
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
                raise StoryboardError(422, "Schreib zuerst die Geschichte auf.")
            if len(story) > STORY_MAX:
                raise StoryboardError(422, f"Die Geschichte ist zu lang (höchstens {STORY_MAX} Zeichen).")
            out["geschichte"] = story
        if "anzahl" in data or not partial:
            try:
                n = int(data.get("anzahl") if data.get("anzahl") is not None else DEFAULT_SHOTS)
            except (TypeError, ValueError):
                raise StoryboardError(422, "Die Zahl der Shots ist keine Zahl.") from None
            if not MIN_SHOTS <= n <= MAX_SHOTS:
                raise StoryboardError(422, f"Ein Storyboard hat {MIN_SHOTS} bis {MAX_SHOTS} Shots.")
            out["anzahl"] = n
        if "format" in data or not partial:
            fmt = str(data.get("format") or "breit")
            if fmt not in FORMATS:
                raise StoryboardError(422, "Unbekanntes Format. Erlaubt: " + ", ".join(FORMATS) + ".")
            out["format"] = fmt
        if "stil" in data or not partial:
            out["stil"] = _line(data.get("stil"), STYLE_MAX)
        if "titel" in data:
            out["titel"] = _line(data.get("titel"), TITLE_MAX)
        if "seed_modus" in data or not partial:
            mode = str(data.get("seed_modus") or "gleich")
            if mode not in SEED_MODES:
                raise StoryboardError(422, "Seed: erlaubt sind „gleich“ und „zufall“.")
            out["seed_modus"] = mode
        return out

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        fields = self.check_input(data)
        if len(self.list()) >= MAX_STORYBOARDS:
            raise StoryboardError(409, f"Höchstens {MAX_STORYBOARDS} Storyboards. Lösch ein altes.")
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
        """Bearbeiten durch dich: Titel, Format, Stil, Seed-Modus, Shotliste."""
        sb = self.get(sb_id)
        if sb is None:
            return None
        if sb.get("state") == PLANNING:
            raise StoryboardError(409, "Qwen plant dieses Storyboard gerade. Warte kurz oder stopp das Planen.")
        fields = self.check_input({k: v for k, v in data.items() if k != "shots"}, partial=True)
        if "titel" in fields and not fields["titel"]:
            raise StoryboardError(422, "Der Titel ist leer.")
        sb.update(fields)
        if "shots" in data and data["shots"] is not None:
            sb["shots"] = self._merge_shots(sb.get("shots") or [], data["shots"])
        return self._write(sb)

    @staticmethod
    def _merge_shots(old: list[dict[str, Any]], new: list[Any]) -> list[dict[str, Any]]:
        if not isinstance(new, list):
            raise StoryboardError(422, "Die Shotliste fehlt.")
        if len(new) > MAX_SHOTS:
            raise StoryboardError(422, f"Höchstens {MAX_SHOTS} Shots.")
        by_id = {s.get("id"): s for s in old}
        used: set[str] = set()
        out: list[dict[str, Any]] = []
        for item in new:
            if not isinstance(item, dict):
                raise StoryboardError(422, "Ein Shot ist kein Objekt.")
            prompt = _line(item.get("prompt"), PROMPT_MAX)
            if not prompt:
                raise StoryboardError(422, "Jeder Shot braucht einen Prompt.")
            sid = item.get("id")
            prev = by_id.get(sid) if isinstance(sid, str) and SHOT_ID_RE.match(sid) and sid not in used else None
            # Eine doppelte Id (z. B. aus einem Wettlauf beim Speichern) wird ein neuer Shot:
            # zwei Shots mit derselben Id würden Bild, Auftrag und Rendern vermischen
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
