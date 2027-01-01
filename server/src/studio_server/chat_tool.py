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
the text stream, `parse_calls` reads them. Studio orders an image for each of them.

In the history a job appears as `tool_calls` on the answer, followed by a `tool` message
with the result (`tool_result`). A chat without the tool gets the job as a short note in the text
(`auftrag_note`).

The tool name, the format keys and the states stay German (stored data). Descriptions
and results for Qwen and the reasons shown on a card follow the UI language (`tool.*`).
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

from . import i18n
from .api_tools import BEGINNING_CHARS, CLOSE_TAG, OPEN_TAG, call_begins, copied
from .engine import SIZES
from .i18n import msg
from .visible_text import own_marks, visible

i18n.register({
    "tool.description": {
        "en": (
            "Creates an image in Cloudfree Studio ({model}, {time}) from an English "
            "prompt; the image appears in the chat and in the gallery. Only call it when the user "
            "explicitly wants a new image, photo or illustration, not for questions about images or an attached "
            "photo: answer those in words. Never call it for a question, a choice, buttons or a list: they "
            "belong in your answer as text. At most 4 calls per answer. Write nothing after the call: Cloudfree Studio reports the "
            "result itself."
        ),
        "de": (
            "Erzeugt in Cloudfree Studio ein Bild ({model}, {time}) aus einem englischen "
            "Prompt; das Bild erscheint im Chat und in der Galerie. Nur aufrufen, wenn der Nutzer "
            "ausdrücklich ein neues Bild, Foto oder eine Illustration haben will, nicht bei "
            "Fragen über Bilder oder ein angehängtes Foto: Die beantwortest du mit Worten. Nie aufrufen für "
            "eine Frage, eine Auswahl, Auswahlknöpfe oder eine Liste: Die gehören als Text in deine Antwort. Höchstens 4 Aufrufe pro Antwort. Nach dem Aufruf nichts mehr schreiben: "
            "Cloudfree Studio meldet das Ergebnis selbst."
        ),
    },
    "tool.no_model": {
        "en": " This computer has no image model yet: the image is only noted in the chat, with a button to add a model.",
        "de": " Auf diesem Computer fehlt noch ein Bildmodell: Das Bild wird im Chat nur vorgemerkt, mit einem Knopf für ein Modell.",
    },
    # Rough on purpose: a new text here makes the engine read the whole chat again
    "tool.time.seconds": {"en": "takes a few seconds", "de": "dauert ein paar Sekunden"},
    "tool.time.minute": {"en": "takes about a minute", "de": "dauert etwa eine Minute"},
    "tool.time.minutes": {"en": "takes several minutes", "de": "dauert mehrere Minuten"},
    "tool.time.long": {"en": "takes a quarter of an hour or longer", "de": "dauert eine Viertelstunde oder länger"},
    "tool.image_model": {"en": "with the image model on this computer", "de": "mit dem Bildmodell auf diesem Computer"},
    "tool.known_characters": {
        "en": " Known characters (write them exactly like this in the prompt when the user names them): {names}.",
        "de": " Bekannte Figuren (genau so in den Prompt schreiben, wenn der Nutzer sie nennt): {names}.",
    },
    "tool.format_description": {
        "en": "quer 4:3 landscape (default), hoch 3:4 portrait, quadrat 1:1 square, breit 16:9 wide, story 9:16",
        "de": "quer 4:3 (Standard), hoch 3:4, quadrat 1:1, breit 16:9, story 9:16",
    },
    # For a model that calls a tool it was not offered
    "tool.unknown_tool": {
        "en": "There is no tool “{name}”. Tools here: {tools}. Use one of them if it helps, or answer without a tool.",
        "de": "Ein Werkzeug „{name}“ gibt es nicht. Hier gibt es: {tools}. Nimm eins davon, wenn es hilft, oder antworte ohne Werkzeug.",
    },
    # Reason shown on a card when a call could not become an image
    "tool.empty_prompt": {"en": "The prompt was empty.", "de": "Der Prompt war leer."},
    # Results for Qwen (in the history as tool messages)
    "tool.no_sheet": {"en": "without sheet", "de": "ohne Blatt"},
    "tool.result.proposed": {
        "en": "Image proposed; Cloudfree Studio only makes it when the user orders it.",
        "de": "Bild vorgeschlagen; Cloudfree Studio erstellt es erst, wenn der Nutzer es bestellt.",
    },
    "tool.result.words_too": {
        "en": "The user now sees a button that would make this image. The image does not exist yet: do not describe it as finished, and do "
              "not offer it again. Answer in words what the user wrote about the photo, in the language of the user.",
        "de": "Der Nutzer sieht jetzt einen Knopf, der dieses Bild machen würde. Das Bild gibt es noch nicht: Beschreibe es nicht, als wäre "
              "es fertig, und biete es nicht noch einmal an. Antworte mit Worten auf das, was der Nutzer zum Foto geschrieben hat, in der "
              "Sprache des Nutzers.",
    },
    "tool.result.no_model": {
        "en": "Image noted, not made: this computer has no image model yet. With the button at the image the user adds one and orders the image after that.",
        "de": "Bild vorgemerkt, nicht gemacht: Auf diesem Computer fehlt noch ein Bildmodell. Mit dem Knopf beim Bild fügt der Nutzer eins hinzu und bestellt das Bild danach.",
    },
    "tool.result.discarded": {
        "en": "The user did not order the proposed image.",
        "de": "Der Nutzer hat das vorgeschlagene Bild nicht bestellt.",
    },
    "tool.result.failed": {"en": "Image {sheet} failed: {error}", "de": "Bild {sheet} ist fehlgeschlagen: {error}"},
    "tool.result.done": {
        "en": "Image {sheet} is done ({width}×{height}) and is shown to the user in the chat. You do not see the image yourself.",
        "de": "Bild {sheet} ist fertig ({width}×{height}) und wird dem Nutzer im Chat gezeigt. Du siehst das Bild selbst nicht.",
    },
    "tool.result.cancelled": {"en": "Image {sheet} was cancelled by the user.", "de": "Bild {sheet} wurde vom Nutzer abgebrochen."},
    "tool.result.running": {
        "en": "Image {sheet} has been ordered and is being made right now.",
        "de": "Bild {sheet} ist in Auftrag gegeben und entsteht gerade.",
    },
    "tool.note": {"en": "[Image ordered: “{prompt}” – {result}]", "de": "[Bild bestellt: „{prompt}“ – {result}]"},
})

TOOL_NAME = "bild_erzeugen"
# At most this many drafts per answer (more calls are ignored; the answer then carries
# `auftraege_zu_viele`, the interface shows the number)
MAX_CALLS = 4
PROMPT_MAX = 2000

# Formats Qwen may choose (keys from engine.SIZES)
FORMATS = ("quer", "hoch", "quadrat", "breit", "story")
DEFAULT_FORMAT = "quer"


def rough_time(seconds: float) -> str:
    return msg("tool.time." + next((k for k, top in (("seconds", 25), ("minute", 100), ("minutes", 600)) if seconds <= top), "long"))


def tool_spec(figuren: list[str] | None = None, model: str | None = None, seconds: float = 45, ready: bool = True) -> dict[str, Any]:
    """Tool description in function format (goes into the chat template), in the UI language.

    `model`, `seconds`: the image model that renders here and how long it takes, so that the chat model names no other.
    `ready` False: there is no image model yet (`proposal`)."""
    desc = msg("tool.description", model=model or msg("tool.image_model"), time=rough_time(seconds))
    if not ready:
        desc += msg("tool.no_model")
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


_FENCE_RE = re.compile(r"[\s>*+-]{0,40}(?:\d{1,9}[.)]\s{1,4})?(`{3,}|~{3,})")
_NAMED_RE = re.compile(r'(?:<tool_call>\s*)?(?:<function=([^>\s]{1,200})>|\{\s*"name"\s*:\s*"([^"]{1,200})")')


def _in_code(text: str) -> bool:
    """Does this text end inside a code block or behind an opening backtick?"""
    *rows, last = text.split("\n")
    fence = ""
    for row in rows:
        if mark := _FENCE_RE.match(row):
            rest = row[mark.end():]
            if not fence:
                fence = "" if "`" in rest else mark[1]
            elif mark[1].startswith(fence) and not rest.strip():
                fence = ""
    return bool(fence) or len(re.findall("`+", last)) % 2 == 1


class ToolCallFilter:
    """Separates tool calls from the visible answer text, also across chunk boundaries.

    `feed` returns the text that may be shown right away. What could begin a call is held back until that is clear
    (`api_tools.call_begins`); everything from the first call on is no longer answer text (by the template, Qwen writes
    nothing after a call). A tag that is only mentioned stays text, and so does an example in a code block or in
    backticks, unless it names one of the tools of this answer (`names`).
    """

    def __init__(self, names: Iterable[str] = ()) -> None:
        self._names = list(names)
        self._shown: list[str] = []
        self._hold = ""
        self.raw = ""  # everything from the first call on
        self.started = False

    def feed(self, text: str) -> str:
        if self.started:
            self.raw += text
            return ""
        buf, self._hold = self._hold + text, ""
        at = buf.find("<")
        while at >= 0:
            begins = call_begins(buf, at, self._names)
            if begins:
                before = "".join(self._shown) + buf[:at]
                if copied(before) and not buf.startswith(OPEN_TAG, at):
                    begins = False
                elif _in_code(before):
                    begins = self._ours(buf[at:])
            if begins:
                self.started, self.raw = True, buf[at:]
                if not self.raw.startswith(OPEN_TAG):  # a small model left it out, `parse_calls` needs it
                    self.raw = OPEN_TAG + self.raw
                break
            if begins is None:
                self._hold = buf[at:]
                break
            at = buf.find("<", at + 1)
        ready = buf[:at] if at >= 0 else buf
        self._shown.append(ready)
        return ready

    def _ours(self, call: str) -> bool | None:
        """Does this call name a tool of this answer? None: the name is not there yet."""
        if found := _NAMED_RE.match(call):
            return (found[1] or found[2]) in self._names
        return None if len(call) < BEGINNING_CHARS else False

    def flush(self) -> str:
        """The rest of the text at the end of the answer, also what only looked like a call."""
        out, self._hold = self._hold, ""
        if self.started:
            if CLOSE_TAG not in self.raw or parse_calls(self.raw) or any(f"={n}>" in self.raw or f'"{n}"' in self.raw for n in self._names):
                return ""
            # closed, but nothing in it can be read and it names no tool: an example like <tool_call>{"name": …}</tool_call>
            out, self.raw, self.started = self.raw, "", False
        elif out.startswith((OPEN_TAG, "<function=")):
            # The answer broke off where a call began. A sentence that ends with the bare tag is none.
            before = "".join(self._shown)
            alone = not before or before.endswith("\n") and (out.startswith(OPEN_TAG) or not copied(before))
            if not _in_code(before) and (alone or out.startswith(OPEN_TAG) and out.strip() != OPEN_TAG):
                self.started, self.raw, out = True, out, ""  # `raw` says that the model wrote more than was shown
        return out


_FUNC_RE = re.compile(r"<function=([^>\s]{1,200})>")
_PARAM_RE = re.compile(r"<parameter=([^>\s]{1,200})>")


def split_calls(raw: str) -> tuple[list[str], str]:
    """The inside of every complete call, and the text around them.

    With `find` instead of a pattern: a model that writes only opening marks must not cost a scan to the end for each."""
    blocks, around, at = [], [], 0
    while (start := raw.find(OPEN_TAG, at)) >= 0 and (end := raw.find(CLOSE_TAG, start)) >= 0:
        blocks.append(raw[start + len(OPEN_TAG):end])
        around.append(raw[at:start])
        at = end + len(CLOSE_TAG)
    return blocks, "".join([*around, raw[at:]])


def _arguments(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    at = 0
    while (start := _PARAM_RE.search(text, at)) and (end := text.find("</parameter>", start.end())) >= 0:
        out[start[1]] = text[start.end():end].strip()
        at = end
    return out


def parse_calls(raw: str) -> list[dict[str, Any]]:
    """Complete calls from the held-back text: [{name, arguments}].

    Incomplete blocks (answer cut at the length limit) are dropped. The JSON form
    `{"name": …, "arguments": {…}}` inside the block is understood too.
    """
    calls: list[dict[str, Any]] = []
    for block in split_calls(raw or "")[0]:
        func = _FUNC_RE.search(block)
        end = block.find("</function>", func.end()) if func else -1
        if func and end >= 0:
            calls.append({"name": func[1], "arguments": own_marks(raw, _arguments(block[func.end():end]))})
            continue
        try:
            data = json.loads(block.strip())
        except (ValueError, RecursionError):
            continue
        if isinstance(data, dict) and isinstance(data.get("name"), str):
            args = data.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except (ValueError, RecursionError):
                    args = {}
            calls.append({"name": data["name"], "arguments": own_marks(raw, args) if isinstance(args, dict) else {}})
    return calls


def no_such_tool(called: list[str], offered: list[str]) -> list[dict[str, Any]]:
    """Calls of tools that do not exist: the messages for one more round, so that the model can still answer."""
    names = [visible(name)[:100] for name in called[:MAX_CALLS]]
    return [
        {"role": "assistant", "content": "", "tool_calls": [{"type": "function", "function": {"name": n, "arguments": {}}} for n in names]},
        *({"role": "tool", "content": msg("tool.unknown_tool", name=n, tools=", ".join(offered) or "–")} for n in names),
    ]


# How a question about an attached photo is recognized, and a wish for a picture. English and German; everything else is
# in doubt and gets both, the suggested picture and words
_QUESTION = (r"(wie|was|wer|wen|wem|wessen|wo|woran|wofür|wann|warum|wieso|weshalb|welche[rsnm]?|ist|sind|siehst|erkennst|gibt|"
             r"how|what|who|whose|where|when|why|which|is|are|does|do you see|can you see)\b")
_ASKS = re.compile(rf"\b{_QUESTION}[^?]*\?|^\W*((und|and)\s+)?{_QUESTION}", re.IGNORECASE)
_TELLS = re.compile(
    r"^\W*(bitte\s+|please\s+)?(beschreib|erklär|erzähl|sag|zähl|lies|übersetz|nenn|describe|explain|count|read|translate|tell me|name)",
    re.IGNORECASE)
_WISHES = re.compile(
    r"\b(mache?|machen|machst|erstell\w*|erzeug\w*|generier\w*|zeichne\w*|male|mal|malst|malen|entwirf|entwerf\w*|gestalt\w*|render\w*|"
    r"zeige?|zeigen|zeigst|verwand\w*|änder\w*|bearbeit\w*|füge?|einfüg\w*|hinzufüg\w*|ersetz\w*|entfern\w*|hätte\w*|möchte\w*|will|"
    r"wünsch\w*|brauche|aussehen|aussähe|make|create|draw|generate|paint|show|give|want|need|like|turn|change|edit|add|replace|"
    r"remove|imagine)\b", re.IGNORECASE)
_WHAT_THEY_DO = re.compile(r"\bwas (machen|mache|zeigen)\b", re.IGNORECASE)
_MAL = re.compile(r"\b(einmal|noch mal|nochmal|mal (bitte|kurz|eben|genau|was|etwas|wieder))\b|(?<=\w )mal\b", re.IGNORECASE)
_PLEADS = re.compile(r"^\W*(kannst|könnt\w*|würdest|magst|can|could|would|will) (du|ihr|you)\b", re.IGNORECASE)
_WHAT_IF = re.compile(r"\b(würde\w*|wäre\w*|sähe\w*|käme\w*|stünde\w*|wenn|statt|stattdessen|would|could|if|instead|how about|what about)\b",
                      re.IGNORECASE)
# "How would it look in winter?": the suggested picture is the answer. Words beside it told of a picture that was not there.
_OTHERWISE = re.compile(
    r"\b(wie (sähe|käme)\w*|wie wär\w* (es|das|so was|sowas|'s)\b.{0,20}\b(mit|in|im|bei|als)|(wie|was) (würde|könnte)\b.{0,60}\b(aussehen|wirken)|"
    r"was(,| wäre,?)? wenn|how about|how (would|could) (it|this|that|he|she|they|the|my)\b.{0,60}\blook|what if|what would\b.{0,40}\blook)\b|"
    r"\bwie wär's mit\b", re.IGNORECASE)
_SAYS = re.compile(  # "show" and "give" that want words
    r"\b(zeige?|sage?) (mir|uns)\b,? (mal )?(wo|was|wie|wer|welche\w*|warum)\b|\bgib\b.*\b(titel|namen?|überschrift|text|tipps?|feedback|beschreibung)\b|"
    r"\bshow (me|us) (where|what|how|who|which|why)\b|\bgive\b.*\b(titles?|names?|caption|text|tips?|feedback|description)\b", re.IGNORECASE)


def picture_or_words(text: str) -> str:
    """The model only suggests a picture, although it sees a photo in the chat. What did the person want?
    "picture", "words" (a question about what is there), or "both" if that is not certain."""
    text = _MAL.sub("", _WHAT_THEY_DO.sub("was", text[:2000]))
    if _SAYS.search(text):
        return "words"
    if _OTHERWISE.search(text):
        return "picture"
    asks, wishes = bool(_ASKS.search(text)), bool(_WISHES.search(text))
    if wishes and (not asks or _PLEADS.match(text)):
        return "picture"
    return "words" if (asks or _TELLS.match(text)) and not wishes and not _WHAT_IF.search(text) else "both"


_ENGLISH = re.compile(r"\b(the|is|are|and|how|what|where|with|of|would|it|for|you|this|that|there|do|does|to|my)\b", re.IGNORECASE)
_GERMAN = re.compile(r"\b(der|die|das|ist|sind|und|wie|was|wo|nicht|ein|eine|einen|mit|dem|den|auf|für|ich|du|es|da|zu|im|am|mir)\b|[äöüß]", re.IGNORECASE)


def words_too(raw: str, question: str = "") -> list[dict[str, Any]]:
    """The suggested pictures stay: the messages for one more round, in which the model also answers in words. Their
    language is that of the question, because the model takes over the language of the last thing it reads."""
    english, german = len(_ENGLISH.findall(question)), len(_GERMAN.findall(question))
    lang = None if english == german else "en" if english > german else "de"
    calls = [c for c in parse_calls(raw) if c.get("name") == TOOL_NAME][:MAX_CALLS]
    return [{"role": "assistant", "content": "", "tool_calls": [{"type": "function", "function": {
                "name": TOOL_NAME, "arguments": c.get("arguments") or {}}} for c in calls]},
            *({"role": "tool", "content": msg("tool.result.words_too", lang)} for _ in calls)]


def clean_call(call: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Check a call of the tool for images: ({prompt, format}, None) or (None, reason in the UI language)."""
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
# the context, or no image model is there yet (`grund`). You order them with one click or discard them.
PROPOSED = "vorschlag"
DISCARDED = "verworfen"
NO_MODEL = "modell"


def proposal(clean: dict[str, Any], **more: Any) -> dict[str, Any]:
    width, height = SIZES[clean.get("format") or DEFAULT_FORMAT]
    return {"job_id": None, "sheet": None, "prompt": clean["prompt"], "format": clean.get("format") or DEFAULT_FORMAT,
            "width": width, "height": height, "image_id": None, "state": PROPOSED, "error": None, **more}


def tool_result(auftrag: dict[str, Any]) -> str:
    """Result of a job for Qwen (in the history as a tool message)."""
    sheet = str(auftrag.get("sheet") or msg("tool.no_sheet"))
    state = auftrag.get("state")
    if state == PROPOSED:
        return msg("tool.result.no_model" if auftrag.get("grund") == NO_MODEL else "tool.result.proposed")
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
