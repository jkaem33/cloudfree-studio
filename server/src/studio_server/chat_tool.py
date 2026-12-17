"""Images right in the chat: the tool "bild_erzeugen" (create image) for Qwen3.6.

Qwen gets the tool through the chat template (`tools=[…]`). When Qwen calls it, it writes
a block after the answer

    <tool_call>
    <function=bild_erzeugen>
    <parameter=prompt>
    …
    </parameter>
    </function>
    </tool_call>

(format of the Qwen3.6 template, checked with the real tokenizer: `<tool_call>` is a token
of its own that stays visible when decoding). `ToolCallFilter` keeps these blocks out of
the text stream, `parse_calls` reads them. Studio only creates drafts from them, never a
final: for that Studio asks you (button "As final" on the job card).

In the history a job appears as `tool_calls` on the answer, followed by a `tool` message
with the result (`tool_result`). In image mode (mlx-vlm) there is no tool; then the job is
a short note in the text (`auftrag_note`).

The tool name, the format keys and the states stay German (stored data). Descriptions
and results for Qwen and the reasons shown on a card follow the UI language (`tool.*`).
"""

from __future__ import annotations

import json
import re
from typing import Any

from . import i18n
from .engine import SIZES
from .i18n import msg

i18n.register({
    "tool.description": {
        "en": (
            "Creates an image draft in Cloudfree Studio (Qwen Image 2.1 Turbo, about 45 s) from an English "
            "prompt; the draft appears in the chat and in the gallery. Only call it when the user "
            "explicitly wants an image, photo, illustration or draft, not for questions about images. "
            "At most 4 calls per answer. Write nothing after the call: Cloudfree Studio reports the "
            "result itself."
        ),
        "de": (
            "Erzeugt in Cloudfree Studio einen Bildentwurf (Qwen Image 2.1 Turbo, ca. 45 s) aus einem englischen "
            "Prompt; der Entwurf erscheint im Chat und in der Galerie. Nur aufrufen, wenn der Nutzer "
            "ausdrücklich ein Bild, Foto, eine Illustration oder einen Entwurf haben will, nicht bei "
            "Fragen über Bilder. Höchstens 4 Aufrufe pro Antwort. Nach dem Aufruf nichts mehr schreiben: "
            "Cloudfree Studio meldet das Ergebnis selbst."
        ),
    },
    "tool.known_characters": {
        "en": " Known characters (write them exactly like this in the prompt when the user names them): {names}.",
        "de": " Bekannte Figuren (genau so in den Prompt schreiben, wenn der Nutzer sie nennt): {names}.",
    },
    "tool.format_description": {
        "en": "quer 4:3 landscape (default), hoch 3:4 portrait, quadrat 1:1 square, breit 16:9 wide, story 9:16",
        "de": "quer 4:3 (Standard), hoch 3:4, quadrat 1:1, breit 16:9, story 9:16",
    },
    # Reasons shown on a card when a call could not become a draft
    "tool.unknown_tool": {"en": "Unknown tool “{name}”.", "de": "Unbekanntes Werkzeug „{name}“."},
    "tool.empty_prompt": {"en": "The prompt was empty.", "de": "Der Prompt war leer."},
    # Results for Qwen (in the history as tool messages)
    "tool.no_sheet": {"en": "without sheet", "de": "ohne Blatt"},
    "tool.result.proposed": {
        "en": "Draft proposed; Cloudfree Studio only renders it when the user orders it.",
        "de": "Entwurf vorgeschlagen; Cloudfree Studio rechnet ihn erst, wenn der Nutzer ihn bestellt.",
    },
    "tool.result.discarded": {
        "en": "The user did not order the proposed draft.",
        "de": "Der Nutzer hat den vorgeschlagenen Entwurf nicht bestellt.",
    },
    "tool.result.failed": {"en": "Draft {sheet} failed: {error}", "de": "Entwurf {sheet} ist fehlgeschlagen: {error}"},
    "tool.result.done": {
        "en": "Draft {sheet} is done ({width}×{height}) and is shown to the user in the chat. You do not see the image yourself.",
        "de": "Entwurf {sheet} ist fertig ({width}×{height}) und wird dem Nutzer im Chat gezeigt. Du siehst das Bild selbst nicht.",
    },
    "tool.result.cancelled": {"en": "Draft {sheet} was cancelled by the user.", "de": "Entwurf {sheet} wurde vom Nutzer abgebrochen."},
    "tool.result.running": {
        "en": "Draft {sheet} has been ordered and is being rendered right now.",
        "de": "Entwurf {sheet} ist in Auftrag gegeben und wird gerade gerechnet.",
    },
    "tool.note": {"en": "[Image draft ordered: “{prompt}” – {result}]", "de": "[Bildentwurf bestellt: „{prompt}“ – {result}]"},
})

TOOL_NAME = "bild_erzeugen"
# At most this many drafts per answer (more calls are ignored; the answer then carries
# `auftraege_zu_viele`, the interface shows the number)
MAX_CALLS = 4
PROMPT_MAX = 2000

# Formats Qwen may choose (keys from engine.SIZES)
FORMATS = ("quer", "hoch", "quadrat", "breit", "story")
DEFAULT_FORMAT = "quer"

OPEN_TAG = "<tool_call>"
CLOSE_TAG = "</tool_call>"


def tool_spec(figuren: list[str] | None = None) -> dict[str, Any]:
    """Tool description in function format (goes into the chat template), in the UI language."""
    desc = msg("tool.description")
    if figuren:
        desc += msg("tool.known_characters", names=", ".join(f"@{n}" for n in figuren))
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
                        "description": msg("tool.format_description"),
                    },
                },
                "required": ["prompt"],
            },
        },
    }


class ToolCallFilter:
    """Separates tool calls from the visible answer text, also across chunk boundaries.

    `feed` returns the text that may be shown right away. A started `<tool_call>` is held
    back; everything from the first call on is no longer answer text (by the template, Qwen
    writes nothing after a call).
    """

    def __init__(self) -> None:
        self._hold = ""
        self.raw = ""  # everything from the first <tool_call> on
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
        # hold back an end that could be the start of "<tool_call>"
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
    """Complete calls from the held-back text: [{name, arguments}].

    Incomplete blocks (answer cut at the length limit) are dropped. The JSON form
    `{"name": …, "arguments": {…}}` inside the block is understood too.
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
    """Check a call: ({prompt, format}, None) or (None, reason in the UI language)."""
    if call.get("name") != TOOL_NAME:
        return None, msg("tool.unknown_tool", name=str(call.get("name")))
    args = call.get("arguments") or {}
    prompt = re.sub(r"\s+", " ", str(args.get("prompt") or "")).strip()
    if len(prompt) >= 2 and prompt[0] == prompt[-1] and prompt[0] in "\"'“”":
        prompt = prompt[1:-1].strip()
    if not prompt:
        return None, msg("tool.empty_prompt")
    fmt = str(args.get("format") or DEFAULT_FORMAT).strip().lower()
    if fmt not in FORMATS:
        fmt = DEFAULT_FORMAT
    return {"prompt": prompt[:PROMPT_MAX], "format": fmt}, None


# Cards not ordered yet: Qwen proposed them while foreign text (documents, knowledge) was in
# the context. You order them with one click or discard them.
PROPOSED = "vorschlag"
DISCARDED = "verworfen"


def proposal(clean: dict[str, Any]) -> dict[str, Any]:
    width, height = SIZES[clean.get("format") or DEFAULT_FORMAT]
    return {"job_id": None, "sheet": None, "prompt": clean["prompt"], "format": clean.get("format") or DEFAULT_FORMAT,
            "width": width, "height": height, "image_id": None, "state": PROPOSED, "error": None}


def tool_result(auftrag: dict[str, Any]) -> str:
    """Result of a job for Qwen (in the history as a tool message)."""
    sheet = str(auftrag.get("sheet") or msg("tool.no_sheet"))
    state = auftrag.get("state")
    if state == PROPOSED:
        return msg("tool.result.proposed")
    if state == DISCARDED:
        return msg("tool.result.discarded")
    if auftrag.get("error") and state in (None, "fehler"):
        return msg("tool.result.failed", sheet=sheet, error=str(auftrag["error"]))
    if state == "fertig":
        return msg("tool.result.done", sheet=sheet, width=str(auftrag.get("width")), height=str(auftrag.get("height")))
    if state == "abgebrochen":
        return msg("tool.result.cancelled", sheet=sheet)
    return msg("tool.result.running", sheet=sheet)


def auftrag_note(auftrag: dict[str, Any]) -> str:
    """Short text note instead of a tool call (image mode, summarizing)."""
    prompt = str(auftrag.get("prompt") or "")
    if len(prompt) > 160:
        prompt = prompt[:157] + "…"
    return msg("tool.note", prompt=prompt, result=tool_result(auftrag))


def as_tool_call(auftrag: dict[str, Any]) -> dict[str, Any]:
    args: dict[str, Any] = {"prompt": auftrag.get("prompt") or ""}
    if auftrag.get("format"):
        args["format"] = auftrag["format"]
    return {"type": "function", "function": {"name": TOOL_NAME, "arguments": args}}
