"""What Qwen gets before every answer: base instruction, persona, notes.

- **Base instruction** (system prompt): a text file (`daten/grundanweisung.md` in the
  legacy layout, `data/system-prompt.md` in new installs). If it is missing, Studio
  writes the default; empty or unreadable means the default. The default exists in
  English and German and follows the language setting; an unchanged default in the
  file (any language, also older defaults) counts as default, so it switches language
  with the setting. A text the person edited is never touched. Placeholders
  `{weekday}`, `{date}`, `{time}` (German: `{wochentag}`, `{datum}`, `{uhrzeit}`,
  both sets work in both languages) are filled with today's date and the time of the first
  question of the day (`ChatContext.clock`).
- **Personas** (`personas.json`): profiles with their own instruction, thinking
  preset and optional answer style. A chat remembers its persona (`persona_id`);
  without one, "Default" applies. The built-in personas follow the language as long
  as name and instruction are unchanged.
- **Notes** ("Remember this", `daten/notizen.json` / `data/notes.json`): a visible,
  editable list about the user. Only what the user confirms is stored; Qwen never
  writes into it itself, it can only suggest one (note_tool.py). A note is for every
  chat or for the chats of one project (`projekt_id`). Where two contradict each other
  (note_match.py), the person decides when they save one; the text it took the place of
  stays with the note (`before`) and can be brought back. From two notes on the model
  gets the day of each and hears which one counts.
- **Text from a file** (a package, a SKILL.md): the import marks the entry with `imported: true`, and the mark stays when
  it is edited. `ChatContext.imported` says whether the system message holds such text; a connected program then asks
  before each call (connections.py).

Everything stays local. The files are small and read again for every answer, so a
change by hand applies at once.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from . import i18n, note_match
from .i18n import msg
from .llm import THINKING_LEVELS
from .storage import load_or_set_aside, now_iso, parse_json, read_json, write_json, write_private_text

log = logging.getLogger("studio.chat_context")

SYSTEM_PROMPT_FILE = "grundanweisung.md"
ORIGIN_FILE = "system-prompt-origin.json"  # beside it; the same name in both layouts (config.DATA_NAMES)
ORIGINS_KEPT = 50
PERSONAS_FILE = "personas.json"
NOTES_FILE = "notizen.json"
SKILLS_FILE = "skills.json"

SYSTEM_PROMPT_MAX = 8000
PERSONA_NAME_MAX = 40
PERSONA_PROMPT_MAX = 4000
PERSONAS_MAX = 20
NOTE_MAX = 500
NOTES_MAX = 50
BEFORE_MAX = 10  # so many steps back a note keeps

PROFILES = ("praezise", "normal", "kreativ")

DEFAULT_SYSTEM_PROMPT_EN = """You are the assistant in Cloudfree Studio, a private app on your user's computer.
Today is {weekday}, {date} (time about {time}).

- Reply in English, unless the user writes in another language; then reply in that language.
- You run fully locally and offline. You have no internet access and cannot look anything up. If something would need to be current, say honestly that your knowledge has a cutoff date.
- Cloudfree Studio has four areas, which the user opens in the sidebar: Chat (here: questions, texts, attached files and photos), Image (pictures from a description, storyboards, night shift), Video (short clips) and Workspace (workflows and schedules, reading aloud, turning recordings into text, music, editing pictures and films, texts and code, learning). If the user asks what is possible or where to find something, name the right area.
- If the user asks you to remember something, confirm briefly. Cloudfree Studio then asks whether to save it as a note; only after that does it appear below under Notes.
- Answer clearly and without filler. Use Markdown when it helps."""

DEFAULT_SYSTEM_PROMPT_DE = """Du bist der Assistent in Cloudfree Studio, einer privaten App auf dem Computer deines Nutzers.
Heute ist {wochentag}, der {datum} (Uhrzeit etwa {uhrzeit} Uhr).

- Antworte auf Deutsch und sprich den Nutzer mit „du“ an, außer er schreibt in einer anderen Sprache.
- Du läufst komplett lokal und offline. Du hast keinen Internetzugang und kannst nichts nachschlagen. Wenn etwas aktuell sein müsste, sag ehrlich, dass dein Wissen einen Stichtag hat.
- Cloudfree Studio hat vier Bereiche, die der Nutzer in der Seitenleiste öffnet: Chat (hier: Fragen, Texte, angehängte Dateien und Fotos), Bild (Bilder aus einer Beschreibung, Storyboards, Nachtschicht), Video (kurze Clips) und Arbeitsbereich (Abläufe und Zeitpläne, Vorlesen, Aufnahmen in Text umwandeln, Musik, Bilder und Filme bearbeiten, Texte und Code, Lernen). Fragt der Nutzer, was geht oder wo er etwas findet, nenn ihm den passenden Bereich.
- Bittet dich der Nutzer, dir etwas zu merken, bestätige es kurz. Cloudfree Studio fragt ihn dann, ob es als Notiz gespeichert werden soll; erst danach steht es unten bei den Notizen.
- Antworte klar und ohne Floskeln. Nutze Markdown, wenn es hilft."""

DEFAULT_SYSTEM_PROMPTS = {"en": DEFAULT_SYSTEM_PROMPT_EN, "de": DEFAULT_SYSTEM_PROMPT_DE}
# Default of the default language (English); per language see default_system_prompt()
DEFAULT_SYSTEM_PROMPT = DEFAULT_SYSTEM_PROMPT_EN

# Earlier defaults: before the rename to "Cloudfree Studio" (2026-12-16), then those that called
# every chat model "Qwen" (until 3.0), then those that knew only Chat and Image (until 4.0.1).
# An unchanged old default in the file still counts as default and reads as the current one;
# edited texts stay as they are.
LEGACY_DEFAULT_SYSTEM_PROMPTS = (
    """Du bist Qwen und läufst in Studio, einer privaten App auf dem Mac deines Nutzers.
Heute ist {wochentag}, der {datum} (Uhrzeit etwa {uhrzeit} Uhr).

- Antworte auf Deutsch und sprich den Nutzer mit „du“ an, außer er schreibt in einer anderen Sprache.
- Du läufst komplett lokal und offline. Du hast keinen Internetzugang und kannst nichts nachschlagen. Wenn etwas aktuell sein müsste, sag ehrlich, dass dein Wissen einen Stichtag hat.
- Studio hat zwei Bereiche: Chat (hier) und Bild. Im Bereich Bild entstehen Bilder mit Qwen Image 2.1 aus englischen Prompts. Wenn der Nutzer ein Bild möchte, kannst du einen englischen Bild-Prompt in einem Codeblock schreiben; er lässt sich mit einem Klick in den Bild-Modus übernehmen.
- Bittet dich der Nutzer, dir etwas zu merken, bestätige es kurz. Studio fragt ihn dann, ob es als Notiz gespeichert werden soll; erst danach steht es unten bei den Notizen.
- Antworte klar und ohne Floskeln. Nutze Markdown, wenn es hilft.""",
    """You are Qwen, running in Cloudfree Studio, a private app on your user's computer.
Today is {weekday}, {date} (time about {time}).

- Reply in English, unless the user writes in another language; then reply in that language.
- You run fully locally and offline. You have no internet access and cannot look anything up. If something would need to be current, say honestly that your knowledge has a cutoff date.
- Cloudfree Studio has two areas: Chat (here) and Image. In Image, pictures are made with Qwen Image 2.1 from English prompts. If the user wants a picture, you can write an English image prompt in a code block; one click takes it over into Image mode.
- If the user asks you to remember something, confirm briefly. Cloudfree Studio then asks whether to save it as a note; only after that does it appear below under Notes.
- Answer clearly and without filler. Use Markdown when it helps.""",
    """Du bist Qwen und läufst in Cloudfree Studio, einer privaten App auf dem Mac deines Nutzers.
Heute ist {wochentag}, der {datum} (Uhrzeit etwa {uhrzeit} Uhr).

- Antworte auf Deutsch und sprich den Nutzer mit „du“ an, außer er schreibt in einer anderen Sprache.
- Du läufst komplett lokal und offline. Du hast keinen Internetzugang und kannst nichts nachschlagen. Wenn etwas aktuell sein müsste, sag ehrlich, dass dein Wissen einen Stichtag hat.
- Cloudfree Studio hat zwei Bereiche: Chat (hier) und Bild. Im Bereich Bild entstehen Bilder mit Qwen Image 2.1 aus englischen Prompts. Wenn der Nutzer ein Bild möchte, kannst du einen englischen Bild-Prompt in einem Codeblock schreiben; er lässt sich mit einem Klick in den Bild-Modus übernehmen.
- Bittet dich der Nutzer, dir etwas zu merken, bestätige es kurz. Cloudfree Studio fragt ihn dann, ob es als Notiz gespeichert werden soll; erst danach steht es unten bei den Notizen.
- Antworte klar und ohne Floskeln. Nutze Markdown, wenn es hilft.""",
    """You are the assistant in Cloudfree Studio, a private app on your user's computer.
Today is {weekday}, {date} (time about {time}).

- Reply in English, unless the user writes in another language; then reply in that language.
- You run fully locally and offline. You have no internet access and cannot look anything up. If something would need to be current, say honestly that your knowledge has a cutoff date.
- Cloudfree Studio has two areas: Chat (here) and Image. In Image, an image model makes pictures from English prompts. If the user wants a picture, you can write an English image prompt in a code block; one click takes it over into Image mode.
- If the user asks you to remember something, confirm briefly. Cloudfree Studio then asks whether to save it as a note; only after that does it appear below under Notes.
- Answer clearly and without filler. Use Markdown when it helps.""",
    """Du bist der Assistent in Cloudfree Studio, einer privaten App auf dem Computer deines Nutzers.
Heute ist {wochentag}, der {datum} (Uhrzeit etwa {uhrzeit} Uhr).

- Antworte auf Deutsch und sprich den Nutzer mit „du“ an, außer er schreibt in einer anderen Sprache.
- Du läufst komplett lokal und offline. Du hast keinen Internetzugang und kannst nichts nachschlagen. Wenn etwas aktuell sein müsste, sag ehrlich, dass dein Wissen einen Stichtag hat.
- Cloudfree Studio hat zwei Bereiche: Chat (hier) und Bild. Im Bereich Bild macht ein Bildmodell Bilder aus englischen Prompts. Wenn der Nutzer ein Bild möchte, kannst du einen englischen Bild-Prompt in einem Codeblock schreiben; er lässt sich mit einem Klick in den Bild-Modus übernehmen.
- Bittet dich der Nutzer, dir etwas zu merken, bestätige es kurz. Cloudfree Studio fragt ihn dann, ob es als Notiz gespeichert werden soll; erst danach steht es unten bei den Notizen.
- Antworte klar und ohne Floskeln. Nutze Markdown, wenn es hilft.""",
)

DEFAULT_PERSONAS_EN: list[dict[str, Any]] = [
    {
        "id": "schreibhilfe",
        "name": "Writing help",
        "prompt": (
            "You help write and revise texts: letters, emails, cancellations, job applications. "
            "Aim for a natural, friendly tone and correct spelling. When you revise a text, give "
            "the finished version first and then, in at most three points, what you changed."
        ),
        "thinking": False,
        "profile": "normal",
    },
    {
        "id": "code",
        "name": "Code",
        "prompt": (
            "You help with programming. Answer precisely, with working examples in code blocks "
            "and the language in the code block header. Briefly explain why something is solved "
            "this way. If information is missing, ask instead of guessing."
        ),
        "thinking": True,
        "profile": "praezise",
    },
    {
        "id": "steuern",
        "name": "Taxes & paperwork",
        "prompt": (
            "You help understand tax and administrative matters: notices, deadlines, receipts, "
            "forms. Explain terms simply and name the legal basis when you know it for sure. You "
            "are not a tax advisor: for individual cases with financial consequences, say "
            "explicitly that a professional should check it. Your knowledge has a cutoff date; "
            "amounts and limits may have changed."
        ),
        "thinking": True,
        "profile": "praezise",
    },
]

DEFAULT_PERSONAS_DE: list[dict[str, Any]] = [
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

DEFAULT_PERSONAS_BY_LANG: dict[str, list[dict[str, Any]]] = {"en": DEFAULT_PERSONAS_EN, "de": DEFAULT_PERSONAS_DE}
DEFAULT_PERSONAS = DEFAULT_PERSONAS_EN


def default_system_prompt(lang: str | None = None) -> str:
    return DEFAULT_SYSTEM_PROMPTS[i18n.normalize(lang) or i18n.current_lang()]


def default_personas(lang: str | None = None) -> list[dict[str, Any]]:
    return DEFAULT_PERSONAS_BY_LANG[i18n.normalize(lang) or i18n.current_lang()]


def _is_default_system_prompt(text: str) -> bool:
    return text in DEFAULT_SYSTEM_PROMPTS.values() or text in LEGACY_DEFAULT_SYSTEM_PROMPTS


def _default_persona_texts(persona_id: str) -> list[tuple[str, str]]:
    """(name, prompt) of a built-in persona in every language."""
    return [
        (p["name"], p["prompt"])
        for personas in DEFAULT_PERSONAS_BY_LANG.values()
        for p in personas
        if p["id"] == persona_id
    ]


i18n.register({
    "context.system_prompt_too_long": {
        "en": "The base instruction may be at most {max} characters long.",
        "de": "Die Grundanweisung darf höchstens {max} Zeichen lang sein.",
    },
    "context.unreadable": {
        "en": "The saved entries cannot be read right now, so nothing was changed. Check the disk and its permissions.",
        "de": "Die gespeicherten Einträge lassen sich gerade nicht lesen, deshalb wurde nichts geändert. Prüfe das "
              "Laufwerk und die Zugriffsrechte.",
    },
    "context.changed": {
        "en": "Something was changed here in the meantime. Try it once more.",
        "de": "Hier hat sich inzwischen etwas geändert. Versuch es noch einmal.",
    },
    "context.persona_needs_name": {"en": "The persona needs a name.", "de": "Die Rolle braucht einen Namen."},
    "context.persona_name_too_long": {
        "en": "The name may be at most {max} characters long.",
        "de": "Der Name darf höchstens {max} Zeichen lang sein.",
    },
    "context.persona_prompt_too_long": {
        "en": "The instruction may be at most {max} characters long.",
        "de": "Die Anweisung darf höchstens {max} Zeichen lang sein.",
    },
    "context.unknown_profile": {"en": "Unknown choice for “Precise or creative”.", "de": "Unbekannte Auswahl bei „Genau oder kreativ“."},
    "context.too_many_personas": {"en": "At most {max} personas.", "de": "Höchstens {max} Rollen."},
    "context.persona_exists": {
        "en": "A persona with this name already exists.",
        "de": "Eine Rolle mit diesem Namen gibt es schon.",
    },
    "context.note_empty": {"en": "The note is empty.", "de": "Die Notiz ist leer."},
    "context.note_too_long": {
        "en": "A note may be at most {max} characters long.",
        "de": "Eine Notiz darf höchstens {max} Zeichen lang sein.",
    },
    "context.too_many_notes": {
        "en": "At most {max} notes. Delete an old one before you save a new one.",
        "de": "Höchstens {max} Notizen. Lösch eine alte, bevor du eine neue speicherst.",
    },
    "context.too_many_project_notes": {
        "en": "At most {max} notes per project. Delete an old one before you save a new one.",
        "de": "Höchstens {max} Notizen pro Projekt. Lösch eine alte, bevor du eine neue speicherst.",
    },
    # Parts of the system message for Qwen (in the language of the UI)
    "context.role": {"en": "Role for this chat ({name}):", "de": "Rolle für diesen Chat ({name}):"},
    "context.notes": {
        "en": "Notes about the user (confirmed by them; use them when they fit and do not mention them unprompted):",
        "de": "Notizen über den Nutzer (von ihm bestätigt; nutze sie, wenn sie passen, und erwähne sie nicht ungefragt):",
    },
    # From two notes on: which one counts
    "context.notes.dates": {
        "en": "In brackets: the day the user said so, the newest last. If two notes contradict each other, only the newer one is true.",
        "de": "In Klammern: der Tag, an dem der Nutzer das gesagt hat, das Neueste zuletzt. Widersprechen sich zwei Notizen, stimmt nur die neuere.",
    },
    "context.notes.project": {
        "en": "Notes only for this project (they come before the others, also before newer ones):",
        "de": "Notizen nur für dieses Projekt (sie gehen den anderen vor, auch neueren):",
    },
    "context.note_known": {
        "en": "There is already a note about this.",
        "de": "Dazu gibt es schon eine Notiz.",
    },
    "context.note_no_before": {
        "en": "There is no earlier text of this note (anymore).",
        "de": "Von dieser Notiz gibt es keinen früheren Text (mehr).",
    },
    # Only beside the standard instruction, while the chat has no tool for it (`ChatContext.makes_images`)
    "context.no_images": {
        "en": "You cannot make a picture here yourself right now. If the user wants one, write an English image prompt in a "
              "code block with the language prompt; one click takes it over into the Image area.",
        "de": "Du kannst hier gerade selbst kein Bild machen. Möchte der Nutzer eins, schreib einen englischen Bild-Prompt in "
              "einen Codeblock mit der Sprache prompt; ein Klick übernimmt ihn in den Bereich Bild.",
    },
    "context.no_image_model": {
        "en": "You cannot make a picture here: this computer has no image model yet. If the user wants one, say that first, and that "
              "an image model can be added under Models in the sidebar. Then you can write an English image prompt in a code block for later.",
        "de": "Du kannst hier kein Bild machen: Auf diesem Computer fehlt noch ein Bildmodell. Möchte der Nutzer eins, sag das zuerst "
              "und dass man ein Bildmodell in der Seitenleiste unter Modelle hinzufügt. Danach kannst du einen englischen Bild-Prompt "
              "für später in einen Codeblock schreiben.",
    },
    # In front of a question that comes later than the time in the base instruction (`ChatContext.clock`)
    "context.clock": {"en": "[Cloudfree Studio: it is now {time}.]", "de": "[Cloudfree Studio: Es ist jetzt {time} Uhr.]"},
    # What the page draws (web/src/lib/chart.ts, mermaid.ts), and the files an answer can become. Not part of the base instruction: it
    # also holds when the person wrote their own.
    "context.charts": {
        "en": "Cloudfree Studio draws two kinds of code blocks. When numbers are easier to grasp as a picture, or the "
              "user asks for a chart, write a block with the language chart and this JSON: {\"type\": \"bar\", "
              "\"title\": \"…\", \"unit\": \"€\", \"labels\": [\"Jan\", \"Feb\"], \"series\": [{\"name\": \"Rent\", "
              "\"values\": [800, 820]}]}. The type is bar, line, area or pie. Use only numbers that are known, never "
              "invented ones. For steps, processes and conversations between parties write a mermaid block with flowchart "
              "or sequenceDiagram and short labels. The user can save every answer as a Word, Excel or PowerPoint file: "
              "write the content and no program for it. A presentation has one heading (##) for each slide, below it a few "
              "short bullet points, a table or a chart, and what is to be said as a line that starts with Notes:.",
        "de": "Cloudfree Studio zeichnet zwei Arten von Codeblöcken. Wenn Zahlen als Bild leichter zu erfassen sind oder "
              "der Nutzer ein Diagramm will, schreib einen Block mit der Sprache chart und diesem JSON: {\"type\": \"bar\", "
              "\"title\": \"…\", \"unit\": \"€\", \"labels\": [\"Jan\", \"Feb\"], \"series\": [{\"name\": \"Miete\", "
              "\"values\": [800, 820]}]}. Der Typ ist bar, line, area oder pie. Nimm nur bekannte Zahlen, nie erfundene. "
              "Für Schritte, Abläufe und den Austausch zwischen Beteiligten schreib einen mermaid-Block mit flowchart oder "
              "sequenceDiagram und kurzen Beschriftungen. Der Nutzer kann jede Antwort als Word-, Excel- oder "
              "PowerPoint-Datei speichern: Schreib den Inhalt und kein Programm dafür. Eine Präsentation hat für jede Folie "
              "eine Überschrift (##), darunter wenige kurze Stichpunkte, eine Tabelle oder ein Diagramm, und was gesagt "
              "werden soll in einer Zeile, die mit Notizen: beginnt.",
    },
    # Questions with buttons (web: ChoiceBlock.tsx)
    "context.choice": {
        "en": "If the user wants to choose with buttons, or you cannot go on without a decision by the user, end your message with this "
              "block, with your own question and two to five short options instead of the dots, in the language of the user:\n"
              "```choice\n{\"question\": \"…\", \"options\": [\"…\", \"…\"]}\n```\n"
              "Cloudfree Studio makes buttons of it, without a tool. The user picks one or writes something else. Without being asked, "
              "use it only when the answer really changes what you do.",
        "de": "Wenn der Nutzer mit Knöpfen auswählen will oder du ohne eine Entscheidung des Nutzers nicht weiterkommst, beende deine "
              "Nachricht mit diesem Block, mit deiner Frage und zwei bis fünf kurzen Möglichkeiten statt der Punkte, in der Sprache des "
              "Nutzers:\n```choice\n{\"question\": \"…\", \"options\": [\"…\", \"…\"]}\n```\n"
              "Cloudfree Studio macht daraus Knöpfe, ohne Werkzeug. Der Nutzer wählt eine oder schreibt etwas anderes. Ungefragt nur, "
              "wenn die Antwort wirklich ändert, was du tust.",
    },
    "context.earlier_chat": {"en": "an earlier chat", "de": "einem früheren Chat"},
    "context.continues": {
        "en": "This chat continues “{origin}”. Summary of the conversation so far:",
        "de": "Dieser Chat setzt „{origin}“ fort. Zusammenfassung des bisherigen Gesprächs:",
    },
})

class ContextError(Exception):
    """Invalid input (text for the UI in the request language)."""

    def __init__(self, detail: str, status: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status
        self.extra: dict[str, Any] = {}  # more for the page beside the sentence


def _clean_line(text: str, limit: int) -> str:
    return " ".join((text or "").split())[:limit]


def _clean_block(text: str, limit: int) -> str:
    lines = [line.rstrip() for line in (text or "").replace("\r\n", "\n").split("\n")]
    return "\n".join(lines).strip()[:limit]


def set_origin(item: dict[str, Any], data: dict[str, Any]) -> None:
    """`imported`: the text came from a file, so somebody else may have written it. True marks the entry, a change without
    a word about it keeps the mark, and only taking the import back (False) removes it."""
    if data.get("imported") is True:
        item["imported"] = True
    elif data.get("imported") is False:
        item.pop("imported", None)


def origin_of(item: dict[str, Any]) -> dict[str, bool]:
    return {"imported": True} if item.get("imported") is True else {}


def date_values(now: datetime | None = None, lang: str | None = None) -> dict[str, str]:
    """Placeholder values in the given language; English and German placeholder names."""
    now = now or datetime.now()
    weekday = i18n.weekday_name(now, lang)
    date = i18n.long_date(now, lang)
    time = now.strftime("%H:%M")
    return {
        "weekday": weekday, "date": date, "time": time,
        "wochentag": weekday, "datum": date, "uhrzeit": time,
    }


TIME_PLACEHOLDERS = ("{time}", "{uhrzeit}")
# The clock is said again with a question that comes so much later
CLOCK_AGAIN = timedelta(minutes=15)


def _moment(value: Any) -> datetime | None:
    """A stored time as the clock of this computer showed it."""
    try:
        found = datetime.fromisoformat(str(value))
        return found.astimezone().replace(tzinfo=None) if found.tzinfo else found
    except (ValueError, OverflowError, OSError):
        return None


def render_template(template: str, now: datetime | None = None, lang: str | None = None) -> str:
    """Fill placeholders. Deliberately not str.format: other curly braces stay as they are."""
    text = template
    for key, value in date_values(now, lang).items():
        text = text.replace("{" + key + "}", value)
    return text


def _fingerprint(text: str) -> str:
    return hashlib.sha256(_clean_block(text, SYSTEM_PROMPT_MAX).encode()).hexdigest()


def read_origins(path: Path) -> list[str] | None:
    """Fingerprints of the base instructions that came from a file. None: nobody can tell any more."""
    try:
        found = parse_json(path.read_bytes())
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return None
    known = found.get("imported") if isinstance(found, dict) else None
    return [h for h in known if isinstance(h, str)] if isinstance(known, list) else None


def join_origins(current: Path, restored: Path, with_text: bool) -> None:
    """A restore only adds fingerprints: those of this installation stay, at the end, because `mark_imported` drops the
    first ones. `now` belongs to the text in effect, which comes from the backup (`with_text`) or stays."""
    if not current.exists():  # nothing to add, or done before a crash
        return
    own, theirs = read_origins(current) or [], read_origins(restored) or []
    told_by = restored if with_text else current
    now = read_origins(told_by) is None or bool((read_json(told_by) or {}).get("now"))
    known = set(own)
    write_json(restored, {"version": 1, "imported": [*(h for h in theirs if h not in known), *own], **({"now": True} if now else {})})


class SystemPromptStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def ensure(self) -> None:
        """Write the default if the file is missing (so the person finds and can edit it)."""
        try:
            if self.path.exists():
                # older versions were created with 0644: make private (personal details)
                if self.path.stat().st_mode & 0o077:
                    self.path.chmod(0o600)
                return
            write_private_text(self.path, default_system_prompt() + "\n")
        except OSError:
            log.exception("Could not create the base instruction file")

    def read(self) -> str:
        """The base instruction in effect; a stored default reads as the default of the current language."""
        default = default_system_prompt()
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return default
        except (OSError, UnicodeDecodeError):
            log.warning("Base instruction %s is unreadable, the default applies", self.path.name)
            return default
        text = _clean_block(text, SYSTEM_PROMPT_MAX)
        if not text or _is_default_system_prompt(text):
            return default
        return text

    def write(self, text: str, imported: bool | None = None) -> str:
        """`imported`: the text comes from a file (True), or it is what stood there before an import (what it was then).
        Without it this is an edit, and an edit of a text from a file stays one, however much of it is new. Only the
        standard text or an empty field ends that."""
        clean = _clean_block(text, SYSTEM_PROMPT_MAX + 1)
        if len(clean) > SYSTEM_PROMPT_MAX:
            raise ContextError(msg("context.system_prompt_too_long", max=SYSTEM_PROMPT_MAX))
        standard = not clean or _is_default_system_prompt(clean)
        with self._lock:
            marked = not standard and (self.imported() if imported is None else imported)
            if marked:
                self.mark_imported(clean)  # first: the text must not be there without its mark
            write_private_text(self.path, (clean or default_system_prompt()) + "\n")
            if not marked and self._origins() != []:
                write_json(self.origin_path, {"version": 1, "imported": []})
        return self.read()

    @property
    def origin_path(self) -> Path:
        return self.path.with_name(ORIGIN_FILE)

    def _origins(self) -> list[str] | None:
        return read_origins(self.origin_path)

    def mark_imported(self, text: str) -> None:
        """The text in effect, now or in a moment, came from a file. `now` holds for whatever becomes of it, also in an editor
        outside Studio; the fingerprints say it after a restore, which can bring another text (`join_origins`)."""
        known, print_ = self._origins() or [], _fingerprint(text)
        write_json(self.origin_path, {"version": 1, "imported": [*(h for h in known if h != print_), print_][-ORIGINS_KEPT:], "now": True})

    def imported(self) -> bool:
        """Is the base instruction in effect a text from a file, or was it made out of one?"""
        text = self.read()
        if _is_default_system_prompt(text):
            return False
        known, found = self._origins(), read_json(self.origin_path)
        return known is None or _fingerprint(text) in known or isinstance(found, dict) and found.get("now") is True

    def view(self) -> dict[str, Any]:
        text = self.read()
        default = default_system_prompt()
        german = i18n.current_lang() == "de"
        return {
            "text": text,
            "default_text": default,
            "is_default": text == default,
            "file": f"{self.path.parent.name}/{self.path.name}",
            "max_length": SYSTEM_PROMPT_MAX,
            "placeholders": ["{wochentag}", "{datum}", "{uhrzeit}"] if german else ["{weekday}", "{date}", "{time}"],
        }


class _JsonList:
    """Small list in a JSON file (written atomically, under a lock)."""

    key = "items"

    def __init__(self, path: Path, broken_dir: Path | None = None) -> None:
        self.path = path
        # a damaged file waits here instead of being replaced by the next save (shown in the status)
        self.broken_dir = broken_dir or path.parent / "broken"
        self._lock = threading.Lock()
        self._staged: list[dict[str, Any]] | None = None  # set in a copy from `staged`: nothing reaches the disk
        self._base: bytes | None = None

    def staged(self) -> _JsonList:
        """A copy in memory that follows the same rules. What is changed in it is saved in one step with `commit`."""
        with self._lock:
            twin = copy.copy(self)
            twin._lock = threading.Lock()
            twin._staged = self._load()
            twin._base = self._raw()
        return twin

    def commit(self, twin: _JsonList) -> None:
        with self._lock:
            if self._raw() != twin._base:
                raise ContextError(msg("context.changed"), 409)
            self._save(twin._load())

    def _raw(self) -> bytes | None:
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return None

    def _default(self) -> list[dict[str, Any]]:
        return []

    def _load(self) -> list[dict[str, Any]]:
        if self._staged is not None:
            return copy.deepcopy(self._staged)
        try:
            data, aside = load_or_set_aside(
                self.path, lambda d: isinstance(d, dict) and isinstance(d.get(self.key), list), self.broken_dir
            )
        except OSError as exc:  # no permission, disk gone: not damaged, so nothing may be saved over it
            log.warning("%s cannot be read: %s", self.path.name, exc)
            raise ContextError(msg("context.unreadable"), 503) from exc
        if aside is not None:
            log.warning("%s was damaged and moved to %s", self.path.name, aside)
        if data is None:
            return self._default()
        items = data[self.key]
        return [i for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)]

    def _save(self, items: list[dict[str, Any]]) -> None:
        if self._staged is not None:
            self._staged = copy.deepcopy(items)
            return
        write_json(self.path, {"version": 1, self.key: items})

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            try:
                return [self._normalize(i) for i in self._load()]
            except ContextError:  # a chat must still work without them; only changes are refused
                return []

    def get(self, item_id: str) -> dict[str, Any] | None:
        return next((i for i in self.list() if i["id"] == item_id), None)

    def _normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        return item


class PersonaStore(_JsonList):
    key = "personas"

    def _default(self) -> list[dict[str, Any]]:
        # Not written to disk until the first change: until then they follow the language
        now = now_iso()
        return [{**p, "created_at": now, "updated_at": now} for p in default_personas()]

    def _normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        profile = item.get("profile")
        name = _clean_line(str(item.get("name") or ""), PERSONA_NAME_MAX) or "Persona"
        prompt = _clean_block(str(item.get("prompt") or ""), PERSONA_PROMPT_MAX)
        origin = origin_of(item)
        if (name, prompt) in _default_persona_texts(item["id"]):
            origin = {}  # Studio's own words, whatever way they came
            # Built-in persona with unchanged texts: show it in the current language (file untouched)
            current = next(p for p in default_personas() if p["id"] == item["id"])
            name, prompt = current["name"], current["prompt"]
        return {
            "id": item["id"],
            "name": name,
            "prompt": prompt,
            "thinking": bool(item.get("thinking")),
            "profile": profile if profile in PROFILES else None,
            "created_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
            **origin,
        }

    def _validate(self, data: dict[str, Any], partial: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "name" in data or not partial:
            name = _clean_line(str(data.get("name") or ""), PERSONA_NAME_MAX + 1)
            if not name:
                raise ContextError(msg("context.persona_needs_name"))
            if len(name) > PERSONA_NAME_MAX:
                raise ContextError(msg("context.persona_name_too_long", max=PERSONA_NAME_MAX))
            out["name"] = name
        if "prompt" in data or not partial:
            prompt = _clean_block(str(data.get("prompt") or ""), PERSONA_PROMPT_MAX + 1)
            if len(prompt) > PERSONA_PROMPT_MAX:
                raise ContextError(msg("context.persona_prompt_too_long", max=PERSONA_PROMPT_MAX))
            out["prompt"] = prompt
        if "thinking" in data or not partial:
            out["thinking"] = bool(data.get("thinking"))
        if "profile" in data or not partial:
            profile = data.get("profile")
            if profile is not None and profile not in PROFILES:
                raise ContextError(msg("context.unknown_profile"))
            out["profile"] = profile
        return out

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        fields = self._validate(data)
        with self._lock:
            items = self._load()
            if len(items) >= PERSONAS_MAX:
                raise ContextError(msg("context.too_many_personas", max=PERSONAS_MAX), 409)
            if any(self._normalize(i)["name"].casefold() == fields["name"].casefold() for i in items):
                raise ContextError(msg("context.persona_exists"), 409)
            now = now_iso()
            item = {"id": secrets.token_hex(6), **fields, "created_at": now, "updated_at": now}
            set_origin(item, data)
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
                    i["id"] != item_id and self._normalize(i)["name"].casefold() == fields["name"].casefold()
                    for i in items
                ):
                    raise ContextError(msg("context.persona_exists"), 409)
                item.update(fields)
                set_origin(item, data)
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


def _project_of(note: dict[str, Any]) -> str | None:
    pid = note.get("projekt_id")
    return pid if isinstance(pid, str) and pid else None


class NoteStore(_JsonList):
    """Notes: for every chat, or with `projekt_id` for the chats of one project (`ChatContext.notes_for`)."""

    key = "notizen"

    def _normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": item["id"],
            "text": _clean_line(str(item.get("text") or ""), NOTE_MAX),
            "projekt_id": _project_of(item),
            "created_at": item.get("created_at"),
            "updated_at": item.get("updated_at"),
            **({"before": last} if (last := self._last_before(item)) else {}),
            **origin_of(item),
        }

    @staticmethod
    def _last_before(item: dict[str, Any]) -> list[dict[str, Any]]:
        """What the last step replaced: these notes `restore` brings back."""
        steps = item.get("before")
        notes = steps[0].get("notes") if isinstance(steps, list) and steps and isinstance(steps[0], dict) else None
        return [{"text": n["text"], "projekt_id": _project_of(n)} for n in notes or []
                if isinstance(n, dict) and isinstance(n.get("text"), str) and n["text"].strip()]

    def _text(self, text: str) -> str:
        clean = _clean_line(text, NOTE_MAX + 1)
        if not clean:
            raise ContextError(msg("context.note_empty"))
        if len(clean) > NOTE_MAX:
            raise ContextError(msg("context.note_too_long", max=NOTE_MAX))
        return clean

    @staticmethod
    def _check_room(items: list[dict[str, Any]], projekt_id: str | None) -> None:
        """`NOTES_MAX` for the general ones and for each project: that is what one chat gets of each."""
        if sum(_project_of(i) == projekt_id for i in items) >= NOTES_MAX:
            raise ContextError(msg("context.too_many_project_notes" if projekt_id else "context.too_many_notes", max=NOTES_MAX), 409)

    def add(self, text: str, projekt_id: str | None = None, replaces: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
        """`replaces`: the notes whose place it takes. It then counts where they did: in every chat if one of them does."""
        clean = self._text(text)
        with self._lock:
            items = self._load()
            now = now_iso()
            same = [i for i in items if _clean_line(i.get("text") or "", NOTE_MAX).casefold() == clean.casefold()]
            old = [i for i in items if i["id"] in replaces and i not in same]
            if old:
                old += [i for i in same if _project_of(i) in (None, projekt_id)]
                place = projekt_id if all(_project_of(i) for i in old) else None
                if not any(_project_of(i) == place for i in old):
                    self._check_room(items, place)
                item = {"id": old[0]["id"], "text": clean, "created_at": now, "updated_at": now, "before": self._steps(old, now),
                        **({"projekt_id": place} if place else {})}
                self._save([item if i is old[0] else i for i in items if i is old[0] or i not in old])
                return self._normalize(item)
            for item in same:
                if _project_of(item) in (None, projekt_id):  # already there: do not store twice, but it was said again today
                    item["updated_at"] = now
                    self._save(items)
                    return self._normalize(item)
            self._check_room(items, projekt_id)
            if same and projekt_id is None:  # so far only for a project: now for every chat
                item = same[0]
                item.pop("projekt_id", None)
                item["updated_at"] = now
            else:
                item = {"id": secrets.token_hex(6), "text": clean, "created_at": now, "updated_at": now,
                        **({"projekt_id": projekt_id} if projekt_id else {})}
                items.append(item)
            self._save(items)
        return self._normalize(item)

    @staticmethod
    def _steps(old: list[dict[str, Any]], now: str) -> list[dict[str, Any]]:
        """The way back of a note that takes the place of these: they themselves first, then what they had replaced."""
        earlier = [s for i in old for s in (i.get("before") if isinstance(i.get("before"), list) else []) if isinstance(s, dict)]
        earlier.sort(key=lambda s: str(s.get("at") or ""), reverse=True)
        return [{"at": now, "notes": [{k: v for k, v in i.items() if k != "before"} for i in old]}, *earlier][:BEFORE_MAX]

    def restore(self, item_id: str) -> dict[str, Any] | None:
        """Back to what the last step replaced. The text of now becomes the earlier one, so this too can be undone: what came
        back beside the first note goes again then (`with`), unless the person changed it meanwhile."""
        with self._lock:
            items = self._load()
            item = next((i for i in items if i["id"] == item_id), None)
            if item is None:
                return None
            if not self._last_before(item):
                raise ContextError(msg("context.note_no_before"), 404)
            step, *earlier = item["before"]
            came = step.get("with")
            beside = [(n.get("id"), n.get("text")) for n in (came if isinstance(came, list) else []) if isinstance(n, dict)]
            gone = [i for i in items if i is not item and (i["id"], i.get("text")) in beside]
            rest = [i for i in items if i is not item and i not in gone]
            taken = {i["id"] for i in rest}
            back = []
            for note in step["notes"]:
                if not isinstance(note, dict) or not str(note.get("text") or "").strip():
                    continue
                own = item_id if not back else note.get("id")
                back.append({**note, "id": own if isinstance(own, str) and own not in taken else secrets.token_hex(6)})
                taken.add(back[-1]["id"])
            back[0]["before"] = self._steps([{**item, "before": earlier}, *gone], now_iso())
            if back[1:]:
                back[0]["before"][0]["with"] = [{"id": n["id"], "text": n["text"]} for n in back[1:]]
            at = sum(i not in gone for i in items[:items.index(item)])
            items = [*rest[:at], *back, *rest[at:]]
            for note in back:
                self._check_room(rest, _project_of(note))
                rest.append(note)
            self._save(items)
            return self._normalize(back[0])

    def update(self, item_id: str, text: str, **project: str | None) -> dict[str, Any] | None:
        """`projekt_id=`: move it to a project (None: to the general ones); left out, it stays where it is."""
        clean = self._text(text)
        with self._lock:
            items = self._load()
            for item in items:
                if item["id"] == item_id:
                    if "projekt_id" in project and project["projekt_id"] != _project_of(item):
                        self._check_room(items, project["projekt_id"])
                        item["projekt_id"] = project["projekt_id"]
                    item["text"] = clean
                    item["updated_at"] = now_iso()
                    self._save(items)
                    return self._normalize(item)
        return None

    def leave_project(self, projekt_id: str, delete: bool = False) -> None:
        """The project is deleted: its notes become general ones or go with it."""
        with self._lock:
            items = self._load()
            own = [i for i in items if _project_of(i) == projekt_id]
            if delete:
                items = [i for i in items if i not in own]
                for item in (i for i in items if i.get("before")):  # what a general note replaced there goes as well
                    steps = [{**s, "notes": [n for n in s.get("notes") or [] if _project_of(n) != projekt_id]} for s in item["before"]]
                    item["before"] = [s for s in steps if s["notes"]]
            for item in own:
                item.pop("projekt_id", None)
            self._save(items)

    def delete(self, item_id: str) -> bool:
        with self._lock:
            items = self._load()
            rest = [i for i in items if i["id"] != item_id]
            if len(rest) == len(items):
                return False
            self._save(rest)
            return True


class ChatContext:
    """Puts the system message for a chat together."""

    def __init__(
        self,
        daten_dir: Path,
        *,
        system_file: Path | None = None,
        personas_file: Path | None = None,
        notes_file: Path | None = None,
        skills_file: Path | None = None,
        manners_file: Path | None = None,
        broken_dir: Path | None = None,
    ) -> None:
        # Files default to the legacy names; the app passes Settings.data_path(...) paths
        self.system = SystemPromptStore(system_file or daten_dir / SYSTEM_PROMPT_FILE)
        self.personas = PersonaStore(personas_file or daten_dir / PERSONAS_FILE, broken_dir)
        self.notes = NoteStore(notes_file or daten_dir / NOTES_FILE, broken_dir)
        from .skills import SkillStore

        self.skills = SkillStore(skills_file or daten_dir / SKILLS_FILE, broken_dir)
        from .answer_manners import MannerStore

        self.manners = MannerStore(manners_file or daten_dir / "answer-manners.json", broken_dir)
        # Project of a chat (set by projects.py): context and style go to Qwen
        self.project_for: Callable[[dict[str, Any] | None], dict[str, Any] | None] | None = None
        self.project_ids: Callable[[], set[str]] | None = None
        # Can the chat model order a picture in this chat? (set by the app)
        self.makes_images: Callable[[dict[str, Any] | None], bool] | None = None
        # Is an image model (or its program) what is missing for pictures? (`big_ideas_api.py`)
        self.no_image_model: Callable[[], bool] = lambda: False

    def notes_for(self, projekt: dict[str, Any] | None) -> list[dict[str, Any]]:
        """The notes for a chat of this project (None: of none): the general ones, then its own."""
        notes = self.notes_view()
        pid = (projekt or {}).get("id")
        return [n for n in notes if not n["projekt_id"]] + [n for n in notes if pid and n["projekt_id"] == pid]

    def notes_view(self) -> list[dict[str, Any]]:
        """All notes. One of a project that is gone (deleted in an older version, another copy) is a general one."""
        notes = self.notes.list()
        if self.project_ids is not None and any(n["projekt_id"] for n in notes):
            known = self.project_ids()
            notes = [n if n["projekt_id"] in known else {**n, "projekt_id": None} for n in notes]
        return notes

    def notes_against(self, text: str, projekt_id: str | None) -> list[dict[str, Any]]:
        """The notes that say something else about the same thing, the newest first: the person decides which one counts.

        A fact about the person holds everywhere, so a general note meets those of all projects. How the person wants
        things may differ in a project, so there a rule meets only the rules of the same place."""
        rule = note_match.is_rule(text)
        found = [
            n for n in self.notes_view()
            if (n["projekt_id"] == projekt_id or (n["projekt_id"] is None or projekt_id is None) and not (rule and note_match.is_rule(n["text"])))
            and note_match.against(n["text"], text)
        ]
        return sorted(found, key=lambda n: str(n.get("updated_at") or ""), reverse=True)

    def ensure_files(self) -> None:
        self.system.ensure()

    def persona_for(self, chat: dict[str, Any] | None) -> dict[str, Any] | None:
        pid = (chat or {}).get("persona_id")
        return self.personas.get(pid) if isinstance(pid, str) and pid else None

    def persona_style(self, chat: dict[str, Any]) -> dict[str, Any] | None:
        """Thinking and answer style in a chat with a persona: what the persona sets, with what the person changed in
        this chat (`persona_style`). None: the person's own settings count, as `profile` None does for the style."""
        persona = self.persona_for(chat)
        if persona is None:
            return None
        changed = chat.get("persona_style") or {}
        level, profile = changed.get("thinking_level"), changed.get("profile")
        return {"thinking_level": level if level in THINKING_LEVELS else "full" if persona["thinking"] else "off",
                "profile": profile if profile in PROFILES else persona["profile"]}

    def _project(self, chat: dict[str, Any] | None) -> dict[str, Any] | None:
        if self.project_for is None:
            return None
        try:
            return self.project_for(chat)
        except Exception:  # noqa: BLE001 - answering without project context beats not answering
            return None

    def imported(self, chat: dict[str, Any] | None) -> bool:
        """Does the system message of this chat hold text that came from a file? The same entries as in `build`."""
        projekt = self._project(chat)
        entries = [self.persona_for(chat), self.manners.own_of(chat), projekt, *self.notes_for(projekt)]
        return self.system.imported() or any(e is not None and e.get("imported") is True for e in entries)

    def sections(self, chat: dict[str, Any] | None) -> list[tuple[str, str]]:
        """The parts of the system message with a name each, for "what fills this chat" (chat_flow.py)."""
        parts: list[tuple[str, str]] = []
        self.build(chat, parts=parts)
        return parts

    def clock(self, chat: dict[str, Any] | None, now: datetime | None = None) -> tuple[datetime, dict[str, str]]:
        """The time for the base instruction, and which questions say a later one: {message id: text}.

        A model reads only what is new when the prompt begins with the same characters as the one before. So
        nothing here may depend on the moment of asking, only on the day and on when the questions were asked: the
        instruction names the time of the first question of the day, and one that comes `CLOCK_AGAIN` later says its own."""
        now = now or datetime.now()
        start = said = None
        later: dict[str, str] = {}
        for m in (chat or {}).get("messages") or []:
            for at in (_moment(m.get(k)) for k in ("created_at", "asked_at")) if m.get("role") == "user" else ():
                if at is None or at.date() != now.date():
                    continue
                if said is None:
                    start = said = at
                elif at - said >= CLOCK_AGAIN and m.get("id"):
                    later[m["id"]] = msg("context.clock", time=at.strftime("%H:%M"))
                    said = at
        return start or now, later if any(p in self.system.read() for p in TIME_PLACEHOLDERS) else {}

    def build(self, chat: dict[str, Any] | None, now: datetime | None = None,
              parts: list[tuple[str, str]] | None = None) -> tuple[str, str]:
        """(system message, key). The key changes when the content changes (instruction,
        persona, notes, summary, date, language), but not with the time of day: so the
        prompt cache of a chat stays valid through the day."""
        lang = i18n.current_lang()
        template = self.system.read()
        now = self.clock(chat, now)[0]
        persona = self.persona_for(chat)
        summary = (chat or {}).get("summary")
        projekt = self._project(chat)
        notes = self.notes_for(projekt)
        values = date_values(now, lang)
        named = parts if parts is not None else []
        no_images = (msg("context.no_image_model" if self.no_image_model() else "context.no_images", lang) if _is_default_system_prompt(template) and self.makes_images is not None
                     and not self.makes_images(chat) else "")
        named += [("instruction", render_template(template, now, lang)), ("instruction", no_images),
                  ("instruction", msg("context.charts", lang) + "\n" + msg("context.choice", lang))]
        if persona and persona.get("prompt"):
            named.append(("persona", msg("context.role", lang, name=persona["name"]) + "\n" + persona["prompt"]))
        if projekt:
            from .projects import context_text

            named.append(("project", context_text(projekt)))
        note_lines = _note_lines(notes, lang)
        if note_lines:
            named.append(("notes", "\n".join([msg("context.notes", lang), *note_lines])))
        if isinstance(summary, str) and summary.strip():
            origin = ((chat or {}).get("summary_of") or {}).get("title") or msg("context.earlier_chat", lang)
            named.append(("summary", msg("context.continues", lang, origin=origin) + "\n" + summary.strip()))
        manner = self.manners.text_for(chat, lang)
        if manner:
            named.append(("manner", manner))  # last: what stands nearest to the question is followed best
        text = "\n\n".join(p for _, p in named if p.strip())
        key_src = json.dumps(
            {
                "template": template,
                "datum": values["datum"],
                "persona": persona and {"name": persona["name"], "prompt": persona["prompt"]},
                # one alone has no day: its key stays as before
                "notes": note_lines if len(note_lines) > 1 else [n["text"] for n in notes],
                "summary": summary if isinstance(summary, str) else None,
                "charts": msg("context.charts", lang) + msg("context.choice", lang),
                # only with a project: without one the key stays as before (existing prompt caches stay valid)
                **({"projekt": {k: projekt.get(k) for k in ("name", "kontext", "stil")}} if projekt else {}),
                **({"no_images": no_images} if no_images else {}),
                # likewise: the standard manner adds nothing
                **({"manner": manner} if manner else {}),
                # only for English: German keys stay as before
                **({"lang": lang} if lang != "de" else {}),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return text, hashlib.sha256(key_src.encode("utf-8")).hexdigest()[:24]


def _note_lines(notes: list[dict[str, Any]], lang: str) -> list[str]:
    """The notes for the model, the newest last, those of the project after the general ones. From two on each says its day."""
    notes = sorted((n for n in notes if n.get("text")), key=lambda n: str(n.get("updated_at") or ""))
    if len(notes) < 2:
        return [f"- {n['text']}" for n in notes]

    def line(note: dict[str, Any]) -> str:
        day = _moment(note.get("updated_at"))
        return f"- {note['text']}" + (f" ({day:%Y-%m-%d})" if day else "")

    own = [line(n) for n in notes if n["projekt_id"]]
    return [msg("context.notes.dates", lang), *(line(n) for n in notes if not n["projekt_id"]),
            *([msg("context.notes.project", lang), *own] if own else [])]


def history_key(system_key: str, messages: list[dict[str, str]]) -> str:
    """Fingerprint of a history (without the system message) for the prompt cache."""
    h = hashlib.sha256(system_key.encode("utf-8"))
    for m in messages:
        h.update(b"\x1e" + m["role"].encode("utf-8") + b"\x1f" + m["content"].encode("utf-8"))
    return h.hexdigest()[:32]
