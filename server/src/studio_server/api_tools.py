"""Tool calling for the local API: what an agent sends, and the calls the model writes.

The model gets the tools through its own chat template (`render_prompt(…, tools=…)`). The Qwen
models of the catalog then write a call as

    <tool_call>
    <function=NAME>
    <parameter=KEY>
    value
    </parameter>
    </function>
    </tool_call>

and older ones (Qwen3, Hermes) as `<tool_call>{"name": …, "arguments": {…}}</tool_call>`. Both are
read here. A template that leaves the tools out, or teaches another form, ends in a clear error:
the calls would otherwise come back as text and an agent would do nothing.

`ToolPlan` goes with one answer: `on_prompt` checks the rendered prompt and, if a call is required,
starts it (the model can then only finish a call), `ToolFilter` keeps the markup out of the text, and
`calls` gives the finished calls. Values arrive as text; the JSON schema of the tool says what they
are. Nothing is executed here: the calls go back to the program that asked.
"""

from __future__ import annotations

import ast
import json
import re
import secrets
from typing import Any

from . import i18n, json_schema
from .i18n import msg

MAX_TOOLS = 128
MAX_TOOL_CHARS = 200_000  # of all descriptions and schemas; the context limit comes first with small models
NAME = re.compile(r"[A-Za-z0-9_.:/-]{1,128}")
OPEN_TAG = "<tool_call>"

i18n.register({
    "localapi.tools.list": {
        "en": "“tools” must be a list of at most {n} entries of the form "
              "{\"type\": \"function\", \"function\": {\"name\", \"description\", \"parameters\"}}.",
        "de": "„tools“ muss eine Liste mit höchstens {n} Einträgen der Form "
              "{\"type\": \"function\", \"function\": {\"name\", \"description\", \"parameters\"}} sein.",
    },
    "localapi.tools.kind": {
        "en": "Only tools of the type “function” work here, not “{kind}”.",
        "de": "Hier funktionieren nur Werkzeuge vom Typ „function“, nicht „{kind}“.",
    },
    "localapi.tools.name": {
        "en": "A tool needs a unique name of letters, digits, “_”, “-”, “.”, “:” or “/” (at most 128 characters): {name}",
        "de": "Ein Werkzeug braucht einen eindeutigen Namen aus Buchstaben, Ziffern, „_“, „-“, „.“, „:“ oder „/“ "
              "(höchstens 128 Zeichen): {name}",
    },
    "localapi.tools.large": {
        "en": "The descriptions of the tools are too long (at most {n} characters in all).",
        "de": "Die Beschreibungen der Werkzeuge sind zu lang (zusammen höchstens {n} Zeichen).",
    },
    "localapi.tools.choice": {
        "en": "“tool_choice” must be none, auto, required or one of the tools by name.",
        "de": "„tool_choice“ muss none, auto, required oder eines der Werkzeuge mit Namen sein.",
    },
    "localapi.tools.legacy": {
        "en": "“{name}” is the old form. Send “tools” and “tool_choice” instead.",
        "de": "„{name}“ ist die alte Form. Schick stattdessen „tools“ und „tool_choice“.",
    },
    "localapi.tools.format": {
        "en": "“response_format” other than text does not work together with tools.",
        "de": "„response_format“ außer text geht nicht zusammen mit Werkzeugen.",
    },
    "localapi.tools.call": {
        "en": "“tool_calls” must be a list of calls with a function name and arguments as a JSON object.",
        "de": "„tool_calls“ muss eine Liste von Aufrufen mit Funktionsname und Argumenten als JSON-Objekt sein.",
    },
    "localapi.tools.none": {
        "en": "The active chat model cannot call tools: its chat template does not know them. "
              "Choose another model under Models.",
        "de": "Das aktive Chatmodell kann keine Werkzeuge aufrufen: Seine Chat-Vorlage kennt sie nicht. "
              "Wähl unter Modelle ein anderes.",
    },
    "localapi.tools.unknown_form": {
        "en": "The active chat model writes tool calls in a form Studio cannot read. "
              "Choose another model under Models.",
        "de": "Das aktive Chatmodell schreibt Werkzeugaufrufe in einer Form, die Studio nicht lesen kann. "
              "Wähl unter Modelle ein anderes.",
    },
    "localapi.tools.broken": {
        "en": "The model started a tool call that is not complete or not readable. Send the request again.",
        "de": "Das Modell hat einen Werkzeugaufruf begonnen, der nicht vollständig oder nicht lesbar ist. "
              "Schick die Anfrage noch einmal.",
    },
})


class ToolsUnsupported(Exception):
    """The model or its template cannot do what the request needs. `run_code` goes into the error event."""

    run_code = "tools_unsupported"


# ---- request --------------------------------------------------------------------------------
def tool(name: Any, description: Any, parameters: Any) -> dict[str, Any]:
    """One tool in the form the chat templates expect. ValueError with a text for the person."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError(msg("localapi.tools.name", name=str(name)[:130]))
    if not isinstance(parameters, dict):
        parameters = {"type": "object", "properties": {}}
    return {"type": "function", "function": {
        "name": name, "description": description if isinstance(description, str) else "", "parameters": parameters}}


def check_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    names = [t["function"]["name"] for t in tools]
    double = next((n for i, n in enumerate(names) if n in names[:i]), None)
    if double is not None:
        raise ValueError(msg("localapi.tools.name", name=double))
    if len(json.dumps(tools, ensure_ascii=False)) > MAX_TOOL_CHARS:
        raise ValueError(msg("localapi.tools.large", n=MAX_TOOL_CHARS))
    return tools


def parse_tools(raw: Any) -> list[dict[str, Any]]:
    """OpenAI `tools`. ValueError with a text for the person."""
    if not raw:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_TOOLS:
        raise ValueError(msg("localapi.tools.list", n=MAX_TOOLS))
    out = []
    for item in raw:
        if isinstance(item, dict) and item.get("type", "function") != "function":
            raise ValueError(msg("localapi.tools.kind", kind=str(item.get("type"))[:60]))
        spec = item.get("function") if isinstance(item, dict) else None
        if not isinstance(spec, dict):
            raise ValueError(msg("localapi.tools.list", n=MAX_TOOLS))
        out.append(tool(spec.get("name"), spec.get("description"), spec.get("parameters")))
    return check_tools(out)


def parse_choice(raw: Any, tools: list[dict[str, Any]]) -> str:
    """`tool_choice` as "none", "auto", "required" or "=NAME"."""
    if raw is None:
        return "auto"
    if raw in ("none", "auto"):
        return raw
    if raw == "required" and tools:
        return raw
    if isinstance(raw, dict) and raw.get("type") == "function":
        spec = raw.get("function")
        name = spec.get("name") if isinstance(spec, dict) else None
        if any(t["function"]["name"] == name for t in tools):
            return f"={name}"
    raise ValueError(msg("localapi.tools.choice"))


def history_call(name: Any, arguments: Any, call_id: Any = None) -> dict[str, Any]:
    """A call of an earlier answer, for the chat template (it wants the arguments as an object)."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments) if arguments.strip() else {}
        except (ValueError, RecursionError):
            arguments = None
    elif arguments is None:
        arguments = {}
    if not isinstance(name, str) or not name or not isinstance(arguments, dict):
        raise ValueError(msg("localapi.tools.call"))
    out: dict[str, Any] = {"type": "function", "function": {"name": name, "arguments": arguments}}
    if isinstance(call_id, str) and call_id:
        out["id"] = call_id
    return out


# ---- what the model writes ------------------------------------------------------------------
class ToolFilter:
    """Keeps tool calls out of the text, also across chunk boundaries (like `chat_tool.ToolCallFilter`).

    A small model sometimes leaves out `<tool_call>` and starts with `<function=NAME>`: for the names
    that were offered, that counts as a call as well. White space before a call is no text either."""

    def __init__(self, names: list[str]) -> None:
        self._tags = [OPEN_TAG, *(f"<function={name}>" for name in names)]
        self._hold = ""
        self.raw = ""
        self.started = False

    def begin(self, raw: str) -> None:
        """The call was already started in the prompt."""
        self.started, self.raw = True, raw

    def feed(self, text: str) -> str:
        if self.started:
            self.raw += text
            return ""
        buf, self._hold = self._hold + text, ""
        found = [at for at in map(buf.find, self._tags) if at >= 0]
        if found:
            self.started, self.raw = True, buf[min(found):]
            return buf[:min(found)].rstrip()
        start = buf.rfind("<")
        if start < 0 or not any(tag.startswith(buf[start:]) for tag in self._tags):
            start = len(buf)
        ready = buf[:start].rstrip()
        self._hold = buf[len(ready):]
        return ready

    def flush(self) -> str:
        out, self._hold = self._hold, ""
        return "" if self.started else out


# A value ends at the `</parameter>` that something of the markup follows: a value may quote the tag itself
_FUNCTION = re.compile(
    r"<function=([^>\s]{1,200})>(.*?)(?:</function>|(?=</tool_call>))(?=\s*(?:</tool_call>|<tool_call>|<function=|\Z))", re.S)
_PARAMETER = re.compile(r"<parameter=([^>\s]{1,200})>(.*?)</parameter>(?=\s*(?:<parameter=|\Z))", re.S)
_START = re.compile(r"<tool_call>\s*|(?=<function=)")


def _kinds(rule: Any, root: Any, depth: int = 0) -> set[str]:
    """The JSON types a schema allows; empty: it does not say."""
    if not isinstance(rule, dict) or depth > 8:
        return set()
    if isinstance(rule.get("$ref"), str):
        try:
            return _kinds(json_schema._target(root, rule["$ref"]), root, depth + 1)
        except json_schema.SchemaError:
            return set()
    if "type" in rule:
        names = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        return {n for n in names if isinstance(n, str)}
    values = rule.get("enum") if isinstance(rule.get("enum"), list) else [rule["const"]] if "const" in rule else []
    found = {n for v in values for n in (*json_schema.TYPES, "number") if json_schema._is(v, n)}
    for key in ("anyOf", "oneOf", "allOf"):
        for child in rule[key] if isinstance(rule.get(key), list) else ():
            found |= _kinds(child, root, depth + 1)
    return found


def _readings(text: str):
    """What a text may mean as a value: JSON first, then as Python writes it (small models mix them up)."""
    def constant(name: str) -> None:
        raise ValueError(name)

    try:
        yield json.loads(text, parse_constant=constant)
    except (ValueError, RecursionError):
        pass
    if text in ("True", "False", "None") or text[:1] in ("[", "{"):
        try:
            value = ast.literal_eval(text)
            json.dumps(value, allow_nan=False)
            yield value
        except (ValueError, SyntaxError, TypeError, RecursionError, MemoryError):
            pass


def typed(text: str, rule: Any, root: Any) -> Any:
    """A parameter in the type its schema asks for. What does not fit stays text: the program that called
    checks the arguments itself, and its error helps the model more than a guess."""
    kinds = _kinds(rule, root)
    if not kinds - {"string"}:
        return text
    for value in _readings(text.strip()):
        for kind in kinds - {"string"}:
            if kind in (*json_schema.TYPES, "number", "integer") and json_schema._is(value, kind):
                return int(value) if kind == "integer" else value
    return text


def _value(text: str) -> str:
    """The template puts every value on lines of its own: one line break on each side is not part of it."""
    text = text[1:] if text.startswith("\n") else text
    return text[:-1] if text.endswith("\n") else text


def parse_calls(raw: str, tools: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """The complete calls in `raw` as [{name, arguments}], and whether everything in it was readable."""
    schemas = {t["function"]["name"]: t["function"]["parameters"] for t in tools}
    calls: list[dict[str, Any]] = []
    at = 0
    while (start := _START.search(raw, at)) is not None:
        at = start.end()
        if raw.startswith("<function=", at):
            block = _FUNCTION.match(raw, at)
            if block is None:
                return calls, False
            at = block.end()
            schema = schemas.get(block[1]) or {}
            known = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
            calls.append({"name": block[1], "arguments": {
                name: typed(_value(text), known.get(name), schema) for name, text in _PARAMETER.findall(block[2])}})
            continue
        try:
            data, at = json.JSONDecoder().raw_decode(raw, at)
            arguments = data.get("arguments", data.get("parameters")) if isinstance(data, dict) else None
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            if not isinstance(data, dict) or not isinstance(data.get("name"), str) or not isinstance(arguments or {}, dict):
                raise ValueError("no call")
        except (ValueError, RecursionError):
            return calls, False
        calls.append({"name": data["name"], "arguments": arguments or {}})
    return calls, True


class ToolPlan:
    """The tools of one answer."""

    def __init__(self, tools: list[dict[str, Any]], choice: str = "auto", parallel: bool = True) -> None:
        self.tools = tools if choice != "none" else []
        self.choice = choice
        self.parallel = parallel
        self.filter = ToolFilter([t["function"]["name"] for t in self.tools])

    @property
    def forced(self) -> bool:
        return self.choice == "required" or self.choice.startswith("=")

    def on_prompt(self, prompt: str) -> str:
        """Runs once the template is applied: only now it shows what the model was told about tools."""
        if not self.tools:
            return prompt
        if not all(t["function"]["name"] in prompt for t in self.tools):
            raise ToolsUnsupported(msg("localapi.tools.none"))
        # The template explains the form before anything of the conversation
        first = re.search(r"<tool_call>\s*(<function=)?", prompt)
        if first is None:
            raise ToolsUnsupported(msg("localapi.tools.unknown_form"))
        if not self.forced:
            return prompt
        # The start of a call: the model can only go on with it
        name = self.choice[1:] if self.choice.startswith("=") else ""
        if first[1]:
            begun = f"{OPEN_TAG}\n<function=" + (f"{name}>\n" if name else "")
        else:
            begun = f'{OPEN_TAG}\n{{"name": "' + (f'{name}", "arguments": ' if name else "")
        self.filter.begin(begun)
        return prompt + begun

    def calls(self, prefix: str = "call_") -> tuple[list[dict[str, Any]], bool]:
        """The calls of the finished answer as [{id, name, arguments}], and whether all of it was readable."""
        found, whole = parse_calls(self.filter.raw, self.tools)
        if not self.parallel:
            found = found[:1]
        return [{"id": prefix + secrets.token_hex(12), **call} for call in found], whole
