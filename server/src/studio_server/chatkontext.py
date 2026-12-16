"""Was Qwen vor jeder Antwort mitbekommt: Grundanweisung, Persona, Notizen.

- **Grundanweisung** (System-Prompt): eine Textdatei `daten/grundanweisung.md`.
  Fehlt sie, legt Studio die Standardfassung an; leer oder unlesbar gilt die
  Standardfassung. Platzhalter `{wochentag}`, `{datum}` und `{uhrzeit}` werden
  bei jeder Antwort mit der Ortszeit des Macs gefüllt.
- **Personas** (`daten/personas.json`): Profile mit eigener Anweisung, eigener
  Denk-Voreinstellung und optional eigenem Antwortstil. Ein Chat merkt sich
  seine Persona (`persona_id`); ohne Persona gilt „Standard“.
- **Notizen** („Merk dir das“, `daten/notizen.json`): eine sichtbare, editierbare
  Liste über den Nutzer. Gespeichert wird nur, was der Nutzer bestätigt; Qwen
  selbst schreibt nie hinein.

Alles bleibt lokal. Die Dateien sind klein und werden bei jeder Antwort neu
gelesen, damit eine Änderung von Hand sofort gilt.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .storage import now_iso, read_json, write_json, write_private_text

log = logging.getLogger("studio.chatkontext")

SYSTEM_PROMPT_FILE = "grundanweisung.md"
PERSONAS_FILE = "personas.json"
NOTES_FILE = "notizen.json"

SYSTEM_PROMPT_MAX = 8000
PERSONA_NAME_MAX = 40
PERSONA_PROMPT_MAX = 4000
PERSONAS_MAX = 20
NOTE_MAX = 500
NOTES_MAX = 50

PROFILES = ("praezise", "normal", "kreativ")

DEFAULT_SYSTEM_PROMPT = """Du bist Qwen und läufst in Cloudfree Studio, einer privaten App auf dem Mac deines Nutzers.
Heute ist {wochentag}, der {datum} (Uhrzeit etwa {uhrzeit} Uhr).

- Antworte auf Deutsch und sprich den Nutzer mit „du“ an, außer er schreibt in einer anderen Sprache.
- Du läufst komplett lokal und offline. Du hast keinen Internetzugang und kannst nichts nachschlagen. Wenn etwas aktuell sein müsste, sag ehrlich, dass dein Wissen einen Stichtag hat.
- Cloudfree Studio hat zwei Bereiche: Chat (hier) und Bild. Im Bereich Bild entstehen Bilder mit Qwen Image 2.1 aus englischen Prompts. Wenn der Nutzer ein Bild möchte, kannst du einen englischen Bild-Prompt in einem Codeblock schreiben; er lässt sich mit einem Klick in den Bild-Modus übernehmen.
- Bittet dich der Nutzer, dir etwas zu merken, bestätige es kurz. Cloudfree Studio fragt ihn dann, ob es als Notiz gespeichert werden soll; erst danach steht es unten bei den Notizen.
- Antworte klar und ohne Floskeln. Nutze Markdown, wenn es hilft."""

# Standardfassungen vor der Umbenennung in „Cloudfree Studio“ (2026-12-16). Eine unveränderte
# alte Standardfassung in daten/grundanweisung.md gilt weiter als Standard und liest sich als
# die neue; selbst geänderte Fassungen bleiben, wie sie sind.
LEGACY_DEFAULT_SYSTEM_PROMPTS = (
    """Du bist Qwen und läufst in Studio, einer privaten App auf dem Mac deines Nutzers.
Heute ist {wochentag}, der {datum} (Uhrzeit etwa {uhrzeit} Uhr).

- Antworte auf Deutsch und sprich den Nutzer mit „du“ an, außer er schreibt in einer anderen Sprache.
- Du läufst komplett lokal und offline. Du hast keinen Internetzugang und kannst nichts nachschlagen. Wenn etwas aktuell sein müsste, sag ehrlich, dass dein Wissen einen Stichtag hat.
- Studio hat zwei Bereiche: Chat (hier) und Bild. Im Bereich Bild entstehen Bilder mit Qwen Image 2.1 aus englischen Prompts. Wenn der Nutzer ein Bild möchte, kannst du einen englischen Bild-Prompt in einem Codeblock schreiben; er lässt sich mit einem Klick in den Bild-Modus übernehmen.
- Bittet dich der Nutzer, dir etwas zu merken, bestätige es kurz. Studio fragt ihn dann, ob es als Notiz gespeichert werden soll; erst danach steht es unten bei den Notizen.
- Antworte klar und ohne Floskeln. Nutze Markdown, wenn es hilft.""",
)

DEFAULT_PERSONAS: list[dict[str, Any]] = [
    {
        "id": "schreibhilfe",
        "name": "Schreibhilfe",
        "prompt": (
            "Du hilfst beim Schreiben und Überarbeiten deutscher Texte: Briefe, E-Mails, Absagen, "
            "Bewerbungen. Achte auf einen natürlichen, freundlichen Ton und korrekte Rechtschreibung. "
            "Wenn du einen Text überarbeitest, gib zuerst die fertige Fassung und danach in höchstens "
            "drei Punkten, was du geändert hast."
        ),
        "thinking": False,
        "profile": "normal",
    },
    {
        "id": "code",
        "name": "Code",
        "prompt": (
            "Du hilfst beim Programmieren. Antworte präzise, mit lauffähigen Beispielen in Codeblöcken "
            "und der Sprache im Codeblock-Kopf. Erkläre kurz, warum etwas so gelöst ist. Wenn dir "
            "Informationen fehlen, frag nach, statt zu raten."
        ),
        "thinking": True,
        "profile": "praezise",
    },
    {
        "id": "steuern",
        "name": "Steuern",
        "prompt": (
            "Du hilfst beim Verstehen deutscher Steuer- und Verwaltungsthemen: Bescheide, Fristen, "
            "Belege, Formulare. Erkläre Begriffe einfach und nenne die Rechtsgrundlage, wenn du sie "
            "sicher kennst. Du bist kein Steuerberater: Sag bei Einzelfällen mit Geldfolgen ausdrücklich, "
            "dass eine Fachperson das prüfen sollte. Dein Wissen hat einen Stichtag; Beträge und "
            "Grenzen können sich geändert haben."
        ),
        "thinking": True,
        "profile": "praezise",
    },
]

WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS = (
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
)


class ContextError(Exception):
    """Ungültige Eingabe (deutscher Text für die Oberfläche)."""

    def __init__(self, detail: str, status: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status


def _clean_line(text: str, limit: int) -> str:
    return " ".join((text or "").split())[:limit]


def _clean_block(text: str, limit: int) -> str:
    lines = [line.rstrip() for line in (text or "").replace("\r\n", "\n").split("\n")]
    return "\n".join(lines).strip()[:limit]


def date_values(now: datetime | None = None) -> dict[str, str]:
    now = now or datetime.now()
    return {
        "wochentag": WEEKDAYS[now.weekday()],
        "datum": f"{now.day}. {MONTHS[now.month - 1]} {now.year}",
        "uhrzeit": now.strftime("%H:%M"),
    }


def render_template(template: str, now: datetime | None = None) -> str:
    """Platzhalter ersetzen. Bewusst kein str.format: andere geschweifte Klammern bleiben stehen."""
    text = template
    for key, value in date_values(now).items():
        text = text.replace("{" + key + "}", value)
    return text


class SystemPromptStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def ensure(self) -> None:
        """Standardfassung anlegen, wenn die Datei fehlt (damit man sie findet und ändern kann)."""
        try:
            if self.path.exists():
                # ältere Fassungen entstanden mit 0644: privat machen (persönliche Angaben)
                if self.path.stat().st_mode & 0o077:
                    self.path.chmod(0o600)
                return
            write_private_text(self.path, DEFAULT_SYSTEM_PROMPT + "\n")
        except OSError:
            log.exception("Grundanweisung konnte nicht angelegt werden")

    def read(self) -> str:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return DEFAULT_SYSTEM_PROMPT
        except (OSError, UnicodeDecodeError):
            log.warning("Grundanweisung %s ist nicht lesbar, Standardfassung gilt", self.path.name)
            return DEFAULT_SYSTEM_PROMPT
        text = _clean_block(text, SYSTEM_PROMPT_MAX)
        if text in LEGACY_DEFAULT_SYSTEM_PROMPTS:
            return DEFAULT_SYSTEM_PROMPT
        return text or DEFAULT_SYSTEM_PROMPT

    def write(self, text: str) -> str:
        clean = _clean_block(text, SYSTEM_PROMPT_MAX + 1)
        if len(clean) > SYSTEM_PROMPT_MAX:
            raise ContextError(f"Die Grundanweisung darf höchstens {SYSTEM_PROMPT_MAX} Zeichen lang sein.")
        write_private_text(self.path, (clean or DEFAULT_SYSTEM_PROMPT) + "\n")
        return self.read()

    def view(self) -> dict[str, Any]:
        text = self.read()
        return {
            "text": text,
            "default_text": DEFAULT_SYSTEM_PROMPT,
            "is_default": text == DEFAULT_SYSTEM_PROMPT,
            "file": f"daten/{self.path.name}",
            "max_length": SYSTEM_PROMPT_MAX,
            "placeholders": ["{wochentag}", "{datum}", "{uhrzeit}"],
        }


class _JsonList:
    """Kleine Liste in einer JSON-Datei (atomar geschrieben, unter einer Sperre)."""

    key = "items"

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _default(self) -> list[dict[str, Any]]:
        return []

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return self._default()
        data = read_json(self.path, default=None)
        items = data.get(self.key) if isinstance(data, dict) else None
        if not isinstance(items, list):
            log.warning("%s ist nicht lesbar; Cloudfree Studio arbeitet ohne diese Einträge", self.path.name)
            return []
        return [i for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)]

    def _save(self, items: list[dict[str, Any]]) -> None:
        write_json(self.path, {"version": 1, self.key: items})

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._normalize(i) for i in self._load()]

    def get(self, item_id: str) -> dict[str, Any] | None:
        return next((i for i in self.list() if i["id"] == item_id), None)

    def _normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        return item


class PersonaStore(_JsonList):
    key = "personas"

    def _default(self) -> list[dict[str, Any]]:
        now = now_iso()
        return [{**p, "created_at": now, "updated_at": now} for p in DEFAULT_PERSONAS]

    def _normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        profile = item.get("profile")
        return {
            "id": item["id"],
            "name": _clean_line(str(item.get("name") or ""), PERSONA_NAME_MAX) or "Persona",
            "prompt": _clean_block(str(item.get("prompt") or ""), PERSONA_PROMPT_MAX),
            "thinking": bool(item.get("thinking")),
            "profile": profile if profile in PROFILES else None,
            "created_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
        }

    def _validate(self, data: dict[str, Any], partial: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "name" in data or not partial:
            name = _clean_line(str(data.get("name") or ""), PERSONA_NAME_MAX + 1)
            if not name:
                raise ContextError("Die Persona braucht einen Namen.")
            if len(name) > PERSONA_NAME_MAX:
                raise ContextError(f"Der Name darf höchstens {PERSONA_NAME_MAX} Zeichen lang sein.")
            out["name"] = name
        if "prompt" in data or not partial:
            prompt = _clean_block(str(data.get("prompt") or ""), PERSONA_PROMPT_MAX + 1)
            if len(prompt) > PERSONA_PROMPT_MAX:
                raise ContextError(f"Die Anweisung darf höchstens {PERSONA_PROMPT_MAX} Zeichen lang sein.")
            out["prompt"] = prompt
        if "thinking" in data or not partial:
            out["thinking"] = bool(data.get("thinking"))
        if "profile" in data or not partial:
            profile = data.get("profile")
            if profile is not None and profile not in PROFILES:
                raise ContextError("Unbekannter Antwortstil.")
            out["profile"] = profile
        return out

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        fields = self._validate(data)
        with self._lock:
            items = self._load()
            if len(items) >= PERSONAS_MAX:
                raise ContextError(f"Höchstens {PERSONAS_MAX} Personas.", 409)
            if any(_clean_line(i.get("name") or "", 99).casefold() == fields["name"].casefold() for i in items):
                raise ContextError("Eine Persona mit diesem Namen gibt es schon.", 409)
            now = now_iso()
            item = {"id": secrets.token_hex(6), **fields, "created_at": now, "updated_at": now}
            items.append(item)
            self._save(items)
        return self._normalize(item)

    def update(self, item_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
        fields = self._validate(data, partial=True)
        with self._lock:
            items = self._load()
            for item in items:
                if item["id"] != item_id:
                    continue
                if "name" in fields and any(
                    i["id"] != item_id and _clean_line(i.get("name") or "", 99).casefold() == fields["name"].casefold()
                    for i in items
                ):
                    raise ContextError("Eine Persona mit diesem Namen gibt es schon.", 409)
                item.update(fields)
                item["updated_at"] = now_iso()
                self._save(items)
                return self._normalize(item)
        return None

    def delete(self, item_id: str) -> bool:
        with self._lock:
            items = self._load()
            rest = [i for i in items if i["id"] != item_id]
            if len(rest) == len(items):
                return False
            self._save(rest)
            return True


class NoteStore(_JsonList):
    key = "notizen"

    def _normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": item["id"],
            "text": _clean_line(str(item.get("text") or ""), NOTE_MAX),
            "created_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
        }

    def _text(self, text: str) -> str:
        clean = _clean_line(text, NOTE_MAX + 1)
        if not clean:
            raise ContextError("Die Notiz ist leer.")
        if len(clean) > NOTE_MAX:
            raise ContextError(f"Eine Notiz darf höchstens {NOTE_MAX} Zeichen lang sein.")
        return clean

    def add(self, text: str) -> dict[str, Any]:
        clean = self._text(text)
        with self._lock:
            items = self._load()
            if len(items) >= NOTES_MAX:
                raise ContextError(f"Höchstens {NOTES_MAX} Notizen. Lösch eine alte, bevor du eine neue speicherst.", 409)
            for item in items:
                if _clean_line(item.get("text") or "", NOTE_MAX).casefold() == clean.casefold():
                    return self._normalize(item)  # gibt es schon: nicht doppelt speichern
            now = now_iso()
            item = {"id": secrets.token_hex(6), "text": clean, "created_at": now, "updated_at": now}
            items.append(item)
            self._save(items)
        return self._normalize(item)

    def update(self, item_id: str, text: str) -> dict[str, Any] | None:
        clean = self._text(text)
        with self._lock:
            items = self._load()
            for item in items:
                if item["id"] == item_id:
                    item["text"] = clean
                    item["updated_at"] = now_iso()
                    self._save(items)
                    return self._normalize(item)
        return None

    def delete(self, item_id: str) -> bool:
        with self._lock:
            items = self._load()
            rest = [i for i in items if i["id"] != item_id]
            if len(rest) == len(items):
                return False
            self._save(rest)
            return True


class ChatContext:
    """Setzt die Systemnachricht für einen Chat zusammen."""

    def __init__(self, daten_dir: Path) -> None:
        self.system = SystemPromptStore(daten_dir / SYSTEM_PROMPT_FILE)
        self.personas = PersonaStore(daten_dir / PERSONAS_FILE)
        self.notes = NoteStore(daten_dir / NOTES_FILE)
        # Projekt eines Chats (projekte.py setzt das): Kontext und Stil gehen an Qwen
        self.project_for: Callable[[dict[str, Any] | None], dict[str, Any] | None] | None = None

    def ensure_files(self) -> None:
        self.system.ensure()

    def persona_for(self, chat: dict[str, Any] | None) -> dict[str, Any] | None:
        pid = (chat or {}).get("persona_id")
        return self.personas.get(pid) if isinstance(pid, str) and pid else None

    def build(self, chat: dict[str, Any] | None, now: datetime | None = None) -> tuple[str, str]:
        """(Systemnachricht, Schlüssel). Der Schlüssel ändert sich, wenn sich der Inhalt
        ändert (Anweisung, Persona, Notizen, Zusammenfassung, Datum), nicht aber mit der
        Uhrzeit: so bleibt der Prompt-Cache eines Chats über den Tag gültig."""
        template = self.system.read()
        persona = self.persona_for(chat)
        notes = self.notes.list()
        summary = (chat or {}).get("summary")
        projekt = None
        if self.project_for is not None:
            try:
                projekt = self.project_for(chat)
            except Exception:  # noqa: BLE001 - ohne Projektkontext antworten ist besser als gar nicht
                projekt = None
        values = date_values(now)
        parts = [render_template(template, now)]
        if persona and persona.get("prompt"):
            parts.append(f"Rolle für diesen Chat ({persona['name']}):\n{persona['prompt']}")
        if projekt:
            from .projekte import context_text

            parts.append(context_text(projekt))
        if notes:
            lines = "\n".join(f"- {n['text']}" for n in notes if n.get("text"))
            parts.append(
                "Notizen über den Nutzer (von ihm bestätigt; nutze sie, wenn sie passen, "
                "und erwähne sie nicht ungefragt):\n" + lines
            )
        if isinstance(summary, str) and summary.strip():
            origin = ((chat or {}).get("summary_of") or {}).get("title") or "einem früheren Chat"
            parts.append(f"Dieser Chat setzt „{origin}“ fort. Zusammenfassung des bisherigen Gesprächs:\n{summary.strip()}")
        text = "\n\n".join(p for p in parts if p.strip())
        key_src = json.dumps(
            {
                "template": template,
                "datum": values["datum"],
                "persona": persona and {"name": persona["name"], "prompt": persona["prompt"]},
                "notes": [n["text"] for n in notes],
                "summary": summary if isinstance(summary, str) else None,
                # nur mit Projekt: ohne bleibt der Schlüssel wie bisher (bestehende Prompt-Caches gelten weiter)
                **({"projekt": {k: projekt.get(k) for k in ("name", "kontext", "stil")}} if projekt else {}),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return text, hashlib.sha256(key_src.encode("utf-8")).hexdigest()[:24]


def history_key(system_key: str, messages: list[dict[str, str]]) -> str:
    """Fingerabdruck eines Verlaufs (ohne Systemnachricht) für den Prompt-Cache."""
    h = hashlib.sha256(system_key.encode("utf-8"))
    for m in messages:
        h.update(b"\x1e" + m["role"].encode("utf-8") + b"\x1f" + m["content"].encode("utf-8"))
    return h.hexdigest()[:32]
