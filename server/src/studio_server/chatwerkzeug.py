"""Bilder direkt im Chat: das Werkzeug „bild_erzeugen“ für Qwen3.6.

Qwen bekommt das Werkzeug über das Chat-Template (`tools=[…]`). Ruft Qwen es auf,
schreibt es nach der Antwort einen Block

    <tool_call>
    <function=bild_erzeugen>
    <parameter=prompt>
    …
    </parameter>
    </function>
    </tool_call>

(Format des Qwen3.6-Templates, geprüft mit dem echten Tokenizer: `<tool_call>` ist ein
eigenes Token, das beim Dekodieren sichtbar bleibt). `ToolCallFilter` hält diese Blöcke
aus dem Text-Stream heraus, `parse_calls` liest sie. Studio legt daraus nur Entwürfe an,
nie ein Final: dafür fragt Studio dich (Knopf „Als Final“ an der Auftragskarte).

Im Verlauf steht ein Auftrag als `tool_calls` an der Antwort und als `tool`-Nachricht
mit dem Ergebnis dahinter (`tool_result`). Im Bildmodus (mlx-vlm) gibt es das Werkzeug
nicht; dann steht der Auftrag als kurzer Hinweis im Text (`auftrag_note`).
"""

from __future__ import annotations

import json
import re
from typing import Any

from .engine import SIZES

TOOL_NAME = "bild_erzeugen"
# Höchstens so viele Entwürfe pro Antwort (mehr Aufrufe werden ignoriert; die Antwort trägt
# dann `auftraege_zu_viele`, die Oberfläche nennt die Zahl)
MAX_CALLS = 4
PROMPT_MAX = 2000

# Formate, die Qwen wählen darf (Schlüssel aus engine.SIZES)
FORMATS = ("quer", "hoch", "quadrat", "breit", "story")
DEFAULT_FORMAT = "quer"

OPEN_TAG = "<tool_call>"
CLOSE_TAG = "</tool_call>"


def tool_spec(figuren: list[str] | None = None) -> dict[str, Any]:
    """Werkzeug-Beschreibung im Funktionsformat (geht ins Chat-Template)."""
    desc = (
        "Erzeugt in Cloudfree Studio einen Bildentwurf (Qwen Image 2.1 Turbo, ca. 45 s) aus einem englischen "
        "Prompt; der Entwurf erscheint im Chat und in der Galerie. Nur aufrufen, wenn der Nutzer "
        "ausdrücklich ein Bild, Foto, eine Illustration oder einen Entwurf haben will, nicht bei "
        "Fragen über Bilder. Höchstens 4 Aufrufe pro Antwort. Nach dem Aufruf nichts mehr schreiben: "
        "Cloudfree Studio meldet das Ergebnis selbst."
    )
    if figuren:
        desc += " Bekannte Figuren (genau so in den Prompt schreiben, wenn der Nutzer sie nennt): " + ", ".join(
            f"@{n}" for n in figuren
        ) + "."
    return {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": (
                            "Detailed English image prompt, 40 to 120 words: subject, composition, "
                            "light, camera, materials, colors, mood. Text that should appear in the "
                            "image goes verbatim in double quotes."
                        ),
                    },
                    "format": {
                        "type": "string",
                        "enum": list(FORMATS),
                        "description": "quer 4:3 (Standard), hoch 3:4, quadrat 1:1, breit 16:9, story 9:16",
                    },
                },
                "required": ["prompt"],
            },
        },
    }


class ToolCallFilter:
    """Trennt Werkzeug-Aufrufe vom sichtbaren Antworttext, auch über Chunk-Grenzen.

    `feed` gibt den Text zurück, der sofort gezeigt werden darf. Ein angefangenes
    `<tool_call>` wird zurückgehalten; alles ab dem ersten Aufruf ist kein Antworttext
    mehr (Qwen schreibt nach einem Aufruf laut Template nichts mehr).
    """

    def __init__(self) -> None:
        self._hold = ""
        self.raw = ""  # alles ab dem ersten <tool_call>
        self.started = False

    def feed(self, text: str) -> str:
        if self.started:
            self.raw += text
            return ""
        buf = self._hold + text
        self._hold = ""
        i = buf.find(OPEN_TAG)
        if i >= 0:
            self.started = True
            self.raw = buf[i:]
            return buf[:i]
        # Ein Ende, das der Anfang von "<tool_call>" sein könnte, zurückhalten
        for k in range(min(len(OPEN_TAG) - 1, len(buf)), 0, -1):
            if OPEN_TAG.startswith(buf[-k:]):
                self._hold = buf[-k:]
                return buf[:-k]
        return buf

    def flush(self) -> str:
        out, self._hold = self._hold, ""
        return "" if self.started else out


_CALL_RE = re.compile(r"<tool_call>(.*?)</tool_call>", re.S)
_FUNC_RE = re.compile(r"<function=([^>\s]+)>(.*?)</function>", re.S)
_PARAM_RE = re.compile(r"<parameter=([^>\s]+)>\n?(.*?)\n?</parameter>", re.S)


def parse_calls(raw: str) -> list[dict[str, Any]]:
    """Vollständige Aufrufe aus dem zurückgehaltenen Text: [{name, arguments}].

    Unvollständige Blöcke (Antwort an der Längengrenze gekürzt) fallen weg. Auch die
    JSON-Form `{"name": …, "arguments": {…}}` im Block wird verstanden.
    """
    calls: list[dict[str, Any]] = []
    for block in _CALL_RE.findall(raw or ""):
        func = _FUNC_RE.search(block)
        if func:
            args = {k: v.strip() for k, v in _PARAM_RE.findall(func.group(2))}
            calls.append({"name": func.group(1).strip(), "arguments": args})
            continue
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("name"), str):
            args = data.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            calls.append({"name": data["name"], "arguments": args if isinstance(args, dict) else {}})
    return calls


def clean_call(call: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Aufruf prüfen: ({prompt, format}, None) oder (None, Grund)."""
    if call.get("name") != TOOL_NAME:
        return None, f"Unbekanntes Werkzeug „{call.get('name')}“."
    args = call.get("arguments") or {}
    prompt = re.sub(r"\s+", " ", str(args.get("prompt") or "")).strip()
    if len(prompt) >= 2 and prompt[0] == prompt[-1] and prompt[0] in "\"'“”":
        prompt = prompt[1:-1].strip()
    if not prompt:
        return None, "Der Prompt war leer."
    fmt = str(args.get("format") or DEFAULT_FORMAT).strip().lower()
    if fmt not in FORMATS:
        fmt = DEFAULT_FORMAT
    return {"prompt": prompt[:PROMPT_MAX], "format": fmt}, None


# Karten, die noch nicht bestellt sind: Qwen schlug sie vor, als fremder Text (Dokumente,
# Wissen) im Kontext stand. Du bestellst sie mit einem Klick oder verwirfst sie.
PROPOSED = "vorschlag"
DISCARDED = "verworfen"


def proposal(clean: dict[str, Any]) -> dict[str, Any]:
    width, height = SIZES[clean.get("format") or DEFAULT_FORMAT]
    return {"job_id": None, "sheet": None, "prompt": clean["prompt"], "format": clean.get("format") or DEFAULT_FORMAT,
            "width": width, "height": height, "image_id": None, "state": PROPOSED, "error": None}


def tool_result(auftrag: dict[str, Any]) -> str:
    """Ergebnis eines Auftrags für Qwen (steht im Verlauf als tool-Nachricht)."""
    sheet = auftrag.get("sheet") or "ohne Blatt"
    state = auftrag.get("state")
    if state == PROPOSED:
        return "Entwurf vorgeschlagen; Cloudfree Studio rechnet ihn erst, wenn der Nutzer ihn bestellt."
    if state == DISCARDED:
        return "Der Nutzer hat den vorgeschlagenen Entwurf nicht bestellt."
    if auftrag.get("error") and state in (None, "fehler"):
        return f"Entwurf {sheet} ist fehlgeschlagen: {auftrag['error']}"
    if state == "fertig":
        return (
            f"Entwurf {sheet} ist fertig ({auftrag.get('width')}×{auftrag.get('height')}) und wird dem "
            "Nutzer im Chat gezeigt. Du siehst das Bild selbst nicht."
        )
    if state == "abgebrochen":
        return f"Entwurf {sheet} wurde vom Nutzer abgebrochen."
    return f"Entwurf {sheet} ist in Auftrag gegeben und wird gerade gerechnet."


def auftrag_note(auftrag: dict[str, Any]) -> str:
    """Kurzer Text-Hinweis statt Werkzeug-Aufruf (Bildmodus, Zusammenfassen)."""
    prompt = str(auftrag.get("prompt") or "")
    if len(prompt) > 160:
        prompt = prompt[:157] + "…"
    return f"[Bildentwurf bestellt: „{prompt}“ – {tool_result(auftrag)}]"


def as_tool_call(auftrag: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = {"prompt": auftrag.get("prompt") or ""}
    if auftrag.get("format"):
        args["format"] = auftrag["format"]
    return {"type": "function", "function": {"name": TOOL_NAME, "arguments": args}}
