"""Einstellungen, die du in Studio selbst änderst (Seite „Einstellungen“).

Datei `daten/einstellungen.json` (0600). Fehlt ein Wert, gilt der Standard. Die
Parameter der Bild-Engine (Modelle, Schritte, Sampler, Shift) bleiben fest und sind
hier bewusst nicht einstellbar (SPEC „Bild-Engine“).

- `leerlauf_minuten`: Qwen nach so vielen Minuten ohne Nutzung entladen (0 = nie).
  None = Standard aus STUDIO_LLM_IDLE_MINUTES (15).
- `standardformat`: Format für ein neues Bild (Schlüssel aus engine.SIZES).
- `papierkorb_tage`: Bilder im Papierkorb nach so vielen Tagen endgültig löschen;
  None = nie (Standard). Endgültiges Löschen gibt es nur als ausdrückliche Einstellung.
- `nacht_ab`: „Später rechnen · nachts“ startet ab dieser Stunde (bis 7 Uhr).
- `abkuehlen_minuten`: Pause nach einem Render, bevor ein „später“-Auftrag startet.
- `bilder_beschreiben`: im Leerlauf deutsche Beschreibungen und Schlagwörter für die
  Galerie schreiben (Helfer-Modell); False = pausiert.
- `wissen_indizieren`: im Leerlauf die freigegebenen Ordner indizieren; False = pausiert.
- `bilder_im_chat`: Qwen darf im Chat selbst Entwürfe bestellen (Werkzeug „bild_erzeugen“);
  False = Qwen bekommt das Werkzeug nicht.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .storage import read_json, write_json

IDLE_CHOICES = (0, 5, 10, 15, 30, 60, 120)
TRASH_DAYS_CHOICES = (7, 30, 90)
NIGHT_START_CHOICES = (20, 21, 22, 23, 0, 1)
COOLDOWN_CHOICES = (0, 1, 3, 5, 10)

DEFAULTS: dict[str, Any] = {
    "leerlauf_minuten": None,
    "standardformat": "quer",
    "papierkorb_tage": None,
    # None = Standard aus dem Betrieb (22 Uhr, 3 Minuten)
    "nacht_ab": None,
    "abkuehlen_minuten": None,
    # Leerlauf-Arbeit (Paket Wissen): an, bis du sie pausierst
    "bilder_beschreiben": True,
    "wissen_indizieren": True,
    # Große Ideen: Bilder direkt im Chat
    "bilder_im_chat": True,
}
# Schalter (true/false) statt Auswahl
BOOL_KEYS = ("bilder_beschreiben", "wissen_indizieren", "bilder_im_chat")


class EinstellungenError(ValueError):
    pass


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
                pass  # unlesbarer Wert: Standard

    def _check(self, key: str, value: Any) -> Any:
        if key == "standardformat":
            if not isinstance(value, str) or value not in self.formats:
                raise EinstellungenError("Unbekanntes Format.")
            return value
        if key in BOOL_KEYS:
            if not isinstance(value, bool):
                raise EinstellungenError(f"„{key}“ braucht true oder false.")
            return value
        if value is None and key != "standardformat":
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise EinstellungenError(f"„{key}“ muss eine ganze Zahl sein.")
        allowed = {
            "leerlauf_minuten": IDLE_CHOICES,
            "papierkorb_tage": TRASH_DAYS_CHOICES,
            "nacht_ab": NIGHT_START_CHOICES,
            "abkuehlen_minuten": COOLDOWN_CHOICES,
        }[key]
        if value not in allowed:
            raise EinstellungenError(f"„{key}“: erlaubt sind {', '.join(str(v) for v in allowed)}.")
        return value

    def update(self, changes: dict[str, Any]) -> dict[str, Any]:
        """Geänderte Werte prüfen und speichern. Gibt {Schlüssel: neuer Wert} der Änderungen zurück."""
        checked: dict[str, Any] = {}
        for key, value in changes.items():
            if key not in DEFAULTS:
                raise EinstellungenError(f"Unbekannte Einstellung „{key}“.")
            checked[key] = self._check(key, value)
        changed = {k: v for k, v in checked.items() if self.values.get(k) != v}
        if changed:
            self.values.update(changed)
            write_json(self.path, self.values, mode=0o600)
        return changed

    def get(self, key: str) -> Any:
        return self.values.get(key, DEFAULTS[key])

    def view(self) -> dict[str, Any]:
        return {
            **self.values,
            "auswahl": {
                "leerlauf_minuten": list(IDLE_CHOICES),
                "papierkorb_tage": list(TRASH_DAYS_CHOICES),
                "nacht_ab": list(NIGHT_START_CHOICES),
                "abkuehlen_minuten": list(COOLDOWN_CHOICES),
                "standardformat": list(self.formats),
            },
        }
