"""Settings you change in Cloudfree Studio itself (page "Settings").

File `daten/einstellungen.json` (legacy layout) or `data/settings.json` (new installs),
mode 0600. A missing value means the default. The image engine parameters (models,
steps, sampler, shift) stay fixed and are deliberately not adjustable here (SPEC
"Image engine"). The JSON keys on disk stay German for compatibility.

- `language`: UI language, "en" or "de". A new Studio takes the one of the computer (`first_language`);
  an installation without a stored value stays English. Also decides the language of
  server messages outside a request and of language-dependent defaults (base
  instruction, personas, AI chat titles, image descriptions).
- `language_auto`: nobody has confirmed `language` yet. The page says so then and may still go by the browser.
- `leerlauf_minuten`: unload Qwen after this many idle minutes (0 = never).
  None = default from STUDIO_LLM_IDLE_MINUTES (15).
- `standardformat`: format for a new image (key from engine.SIZES).
- `papierkorb_tage`: after this many days, delete images in the trash for good and move
  videos there to the Trash of the computer;
  None = never (default). Permanent deletion exists only as an explicit setting.
- `nacht_ab`: "Render later · at night" starts at this hour (until 7 am).
- `abkuehlen_minuten`: pause after a render before a "later" job starts.
- `bilder_beschreiben`: while idle, write descriptions and tags for the gallery
  (helper model); False = paused.
- `wissen_indizieren`: while idle, index the shared folders; False = paused.
- `bilder_im_chat`: Qwen may order drafts in the chat itself (tool "bild_erzeugen");
  False = Qwen does not get the tool.
- `suggest_notes`: the model may suggest a note about the person (note_tool.py); only a click saves it.
- `auto_condense`: condense the older part of a chat before it is full (condense.py).
- `chat_follow_ups`, `chat_recap`, `chat_check`: short extra runs beside the chat (chat_hints.py):
  next questions, "where we stood" after a break, and a look for something overlooked.
- `answer_manner`: manner of answering for new chats (answer_manners.py); None = standard.
- `usage_overview`: the overview of the own use may be counted and shown (usage.py).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import i18n, platform_support
from .i18n import msg
from .storage import read_json, write_json

IDLE_CHOICES = (0, 5, 10, 15, 30, 60, 120)
TRASH_DAYS_CHOICES = (7, 30, 90)
NIGHT_START_CHOICES = (20, 21, 22, 23, 0, 1)
COOLDOWN_CHOICES = (0, 1, 3, 5, 10)
LANGUAGE_CHOICES = i18n.SUPPORTED

DEFAULTS: dict[str, Any] = {
    "language": i18n.DEFAULT_LANGUAGE,
    "language_auto": False,
    "leerlauf_minuten": None,
    "standardformat": "quer",
    "papierkorb_tage": None,
    # None = default from operations (10 pm, 3 minutes)
    "nacht_ab": None,
    "abkuehlen_minuten": None,
    # Idle work (knowledge package): on until you pause it
    "bilder_beschreiben": True,
    "wissen_indizieren": True,
    # Big ideas: images right in the chat
    "bilder_im_chat": True,
    "suggest_notes": True,
    "auto_condense": True,
    # Beside the chat (chat_hints.py); the look after every answer costs time, so it is off
    "chat_follow_ups": True,
    "chat_recap": True,
    "chat_check": False,
    "answer_manner": None,
    "usage_overview": True,
}
# Switches (true/false) instead of a choice
BOOL_KEYS = ("language_auto", "bilder_beschreiben", "wissen_indizieren", "bilder_im_chat", "suggest_notes", "auto_condense", "chat_follow_ups", "chat_recap", "chat_check", "usage_overview")

i18n.register({
    "settings.unknown_format": {"en": "Unknown format.", "de": "Unbekanntes Format."},
    "settings.unknown_language": {
        "en": "Unknown language. Allowed: {choices}.",
        "de": "Unbekannte Sprache. Erlaubt: {choices}.",
    },
    "settings.needs_bool": {"en": "“{key}” needs true or false.", "de": "„{key}“ braucht true oder false."},
    "settings.needs_int": {"en": "“{key}” must be a whole number.", "de": "„{key}“ muss eine ganze Zahl sein."},
    "settings.allowed": {"en": "“{key}”: allowed are {choices}.", "de": "„{key}“: erlaubt sind {choices}."},
    "settings.unknown_manner": {"en": "Unknown manner of answering.", "de": "Unbekannte Antwortart."},
    "settings.first_language": {
        "en": "Studio opens in English, the language of this computer. To change it: Settings › Language.",
        "de": "Studio startet auf Deutsch, der Sprache dieses Computers. Ändern kannst du das unter Einstellungen › Sprache.",
    },
    "settings.unknown_key": {"en": "Unknown setting “{key}”.", "de": "Unbekannte Einstellung „{key}“."},
})


class EinstellungenError(ValueError):
    pass


def read_language(path: Path) -> str:
    """Stored language without building the whole object (start-up output, Mac app)."""
    raw = read_json(path, {})
    lang = i18n.normalize(raw.get("language")) if isinstance(raw, dict) else None
    return lang or i18n.DEFAULT_LANGUAGE


def first_language(settings: Any) -> str | None:
    """The language of the computer for a Studio that never started before, else None: then what is stored counts,
    or English as before. `setup.sh` puts models into a new Studio, but no chats folder."""
    if settings.settings_file.exists() or settings.chats_dir.exists():
        return None
    return i18n.normalize(platform_support.system_language()) or i18n.DEFAULT_LANGUAGE


class Einstellungen:
    def __init__(self, path: Path, formats: tuple[str, ...]) -> None:
        self.path = path
        self.formats = formats
        raw = read_json(path, {})
        data = raw if isinstance(raw, dict) else {}
        self.values: dict[str, Any] = dict(DEFAULTS)
        for key, value in data.items():
            if key not in DEFAULTS:
                continue
            try:
                self.values[key] = self._check(key, value)
            except EinstellungenError:
                pass  # unreadable value: default

    def _check(self, key: str, value: Any) -> Any:
        if key == "language":
            lang = i18n.normalize(value)
            if lang is None:
                raise EinstellungenError(msg("settings.unknown_language", choices=", ".join(LANGUAGE_CHOICES)))
            return lang
        if key == "standardformat":
            if not isinstance(value, str) or value not in self.formats:
                raise EinstellungenError(msg("settings.unknown_format"))
            return value
        if key in BOOL_KEYS:
            if not isinstance(value, bool):
                raise EinstellungenError(msg("settings.needs_bool", key=key))
            return value
        if value is None and key != "standardformat":
            return None
        if key == "answer_manner":  # an unknown id counts as standard, see answer_manners.for_new_chat
            if not isinstance(value, str) or not 0 < len(value) <= 40:
                raise EinstellungenError(msg("settings.unknown_manner"))
            return value
        if isinstance(value, bool) or not isinstance(value, int):
            raise EinstellungenError(msg("settings.needs_int", key=key))
        allowed = {
            "leerlauf_minuten": IDLE_CHOICES,
            "papierkorb_tage": TRASH_DAYS_CHOICES,
            "nacht_ab": NIGHT_START_CHOICES,
            "abkuehlen_minuten": COOLDOWN_CHOICES,
        }[key]
        if value not in allowed:
            raise EinstellungenError(msg("settings.allowed", key=key, choices=", ".join(str(v) for v in allowed)))
        return value

    def check(self, changes: dict[str, Any]) -> dict[str, Any]:
        """The values as they would be stored. Raises EinstellungenError and stores nothing."""
        checked: dict[str, Any] = {}
        for key, value in changes.items():
            if key not in DEFAULTS:
                raise EinstellungenError(msg("settings.unknown_key", key=key))
            checked[key] = self._check(key, value)
        return checked

    def update(self, changes: dict[str, Any]) -> dict[str, Any]:
        """Check and store changed values. Returns {key: new value} of the changes."""
        if "language" in changes:
            changes = {"language_auto": False, **changes}
        changed = {k: v for k, v in self.check(changes).items() if self.values.get(k) != v}
        if changed:
            write_json(self.path, {**self.values, **changed}, mode=0o600)
            self.values.update(changed)
        return changed

    def get(self, key: str) -> Any:
        return self.values.get(key, DEFAULTS[key])

    @property
    def language(self) -> str:
        return self.values.get("language") or i18n.DEFAULT_LANGUAGE

    def view(self) -> dict[str, Any]:
        return {
            **self.values,
            "auswahl": {
                "language": list(LANGUAGE_CHOICES),
                "leerlauf_minuten": list(IDLE_CHOICES),
                "papierkorb_tage": list(TRASH_DAYS_CHOICES),
                "nacht_ab": list(NIGHT_START_CHOICES),
                "abkuehlen_minuten": list(COOLDOWN_CHOICES),
                "standardformat": list(self.formats),
            },
        }
