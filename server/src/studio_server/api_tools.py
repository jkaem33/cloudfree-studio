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
from typing import Any, Iterator

from . import i18n, json_schema
from .i18n import msg
from .visible_text import own_marks, without_marks

MAX_TOOLS = 128
MAX_TOOL_CHARS = 200_000  # of all descriptions and schemas; the context limit comes first with small models
NAME = re.compile(r"[A-Za-z0-9_.:/-]{1,128}")
OPEN_TAG, CLOSE_TAG = "<tool_call>", "</tool_call>"
_COPIED_OPEN, _COPIED_CLOSE = without_marks(OPEN_TAG), without_marks(CLOSE_TAG)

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
_FUNCTION_TAG = "<function="
# No beginning of a call is longer: from here on it is text, however much white space goes on
BEGINNING_CHARS = 600


def call_begins(text: str, at: int, names: list[str]) -> bool | None:
    """Does a call begin at this "<"? None: the text ends before that is clear.

    The tag alone is none: an answer may write about `<tool_call>`. Behind it comes the JSON of a call or a function,
    and behind the function its first parameter or its end."""
    rest = text[at:at + BEGINNING_CHARS]
    unclear = None if len(rest) < BEGINNING_CHARS else False
    wrapped = rest.startswith(OPEN_TAG)
    if wrapped:
        rest = rest[len(OPEN_TAG):].lstrip()
        if rest.startswith("{"):
            rest = rest[1:].lstrip()
            return rest[0] == '"' if rest else unclear
    elif OPEN_TAG.startswith(rest):
        return unclear
    if not rest.startswith(_FUNCTION_TAG):
        return unclear if _FUNCTION_TAG.startswith(rest) else False
    name, closed, rest = rest[len(_FUNCTION_TAG):].partition(">")
    if re.search(r"\s", name) or not wrapped and not any(n == name if closed else n.startswith(name) for n in names):
        return False
    if not closed:
        return unclear
    rest = rest.lstrip()
    return rest[0] in "<{" if rest else unclear


def copied(text: str, at: int | None = None) -> bool:
    """Does `at` (the end of the text) lie in a call that the model repeats from somebody's text? Its tags reached the
    model changed (visible_text.Marks), but the `<function=…>` inside did not."""
    return text.rfind(_COPIED_OPEN, 0, at) > text.rfind(_COPIED_CLOSE, 0, at)


class ToolFilter:
    """Keeps tool calls out of the text, also across chunk boundaries (like `chat_tool.ToolCallFilter`).

    A small model sometimes leaves out `<tool_call>` and starts with `<function=NAME>`: for the names
    that were offered, that counts as a call as well. White space before a call is no text either."""

    def __init__(self, names: list[str]) -> None:
        self._names = names
        self._shown: list[str] = []
        self._hold = self._gap = ""
        self._forced = False
        self.raw = ""
        self.started = False

    def begin(self, raw: str) -> None:
        """The call was already started in the prompt."""
        self.started, self._forced, self.raw = True, True, raw

    def feed(self, text: str) -> str:
        if self.started:
            self.raw += text
            return ""
        buf, self._hold = self._hold + text, ""
        at = buf.find("<")
        while at >= 0:
            begins = call_begins(buf, at, self._names)
            if begins and not buf.startswith(OPEN_TAG, at) and copied("".join(self._shown) + buf[:at]):
                begins = False
            if begins:
                ready = buf[:at].rstrip()
                self.started, self._gap, self.raw = True, buf[len(ready):at], buf[at:]
                return ready
            if begins is None:
                break
            at = buf.find("<", at + 1)
        ready = buf[:at if at >= 0 else len(buf)].rstrip()
        self._hold = buf[len(ready):]
        self._shown.append(ready)
        return ready

    def flush(self) -> str:
        """The rest of the text at the end of the answer, also what only looked like a call."""
        if self.started and not self._forced and self._only_mentioned():
            self.started, self._hold, self.raw = False, self._gap + self.raw, ""
        out, self._hold = self._hold, ""
        return "" if self.started else out

    def _only_mentioned(self) -> bool:
        """Nothing of it can be read, and it names no tool of the program: an example, not a broken call."""
        calls, whole = parse_calls(self.raw, [])
        return not calls and not whole and not any(f"={n}>" in self.raw or f'"{n}"' in self.raw for n in self._names)


# A value ends at the `</parameter>` that something of the markup follows: a value may quote the tag itself
_FUNCTION = re.compile(
    r"<function=([^>\s]{1,200})>(.*?)(?:</function>|(?=</tool_call>))(?=\s*(?:</tool_call>|<tool_call>|<function=|\Z))", re.S)
_PARAMETER = re.compile(r"<parameter=([^>\s]{1,200})>")
_PARAMETER_END = re.compile(r"</parameter>(?=\s*(?:<parameter=|\Z))")
_START = re.compile(r"<tool_call>\s*|(?=<function=)")


def _parameters(block: str) -> Iterator[tuple[str, str]]:
    """Name and text of each parameter. Reads on only while there is an end: many open marks take no longer than one."""
    at = 0
    while (start := _PARAMETER.search(block, at)) and (end := _PARAMETER_END.search(block, start.end())):
        yield start[1], block[start.end():end.start()]
        at = end.end()


class _Steps:
    """How many rules may be looked at for all parameters of an answer: a schema comes from another program."""

    def __init__(self) -> None:
        self.left = json_schema.MAX_STEPS

    def spend(self, count: int) -> bool:
        self.left -= count
        return self.left >= 0


def _kinds(rule: Any, root: Any, steps: _Steps) -> set[str]:
    """The JSON types a schema allows; empty: it does not say, or it is too large to look."""
    found: set[str] = set()
    todo, seen = [rule], set()  # each rule once: a `$ref` can lead back to where it came from
    while todo:
        rule = todo.pop()
        if not steps.spend(1):
            return set()
        if not isinstance(rule, dict) or id(rule) in seen:
            continue
        seen.add(id(rule))
        if isinstance(rule.get("$ref"), str):
            try:
                todo.append(json_schema._target(root, rule["$ref"]))
            except json_schema.SchemaError:
                pass
        elif "type" in rule:
            names = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
            if steps.spend(len(names)):
                found |= {n for n in names if isinstance(n, str)}
        else:
            values = rule.get("enum") if isinstance(rule.get("enum"), list) else [rule["const"]] if "const" in rule else []
            if steps.spend(len(values)):
                found |= {n for v in values for n in (*json_schema.TYPES, "number") if json_schema._is(v, n)}
            for key in ("anyOf", "oneOf", "allOf"):
                todo.extend(rule[key] if isinstance(rule.get(key), list) else ())
    return found


def _storable(value: Any) -> Any:
    """ValueError for what could not be saved or sent on: NaN, infinity and half of an emoji."""
    json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return value


def _readings(text: str):
    """What a text may mean as a value: JSON first, then as Python writes it (small models mix them up)."""
    try:
        yield _storable(json.loads(text))
    except (ValueError, RecursionError):
        pass
    if text in ("True", "False", "None") or text[:1] in ("[", "{"):
        try:
            yield _storable(ast.literal_eval(text))
        except (ValueError, SyntaxError, TypeError, RecursionError, MemoryError):
            pass


def typed(text: str, rule: Any, root: Any, steps: _Steps | None = None) -> Any:
    """A parameter in the type its schema asks for. What does not fit stays text: the program that called
    checks the arguments itself, and its error helps the model more than a guess."""
    kinds = _kinds(rule, root, steps or _Steps())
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
    steps = _Steps()
    at = 0
    while (start := _START.search(raw, at)) is not None:
        at = start.end()
        if raw.startswith("<function=", at):
            if start.start() == at and copied(raw, at):
                at += len("<function=")
                continue
            block = _FUNCTION.match(raw, at)
            if block is None:
                return calls, False
            at = block.end()
            schema = schemas.get(block[1]) or {}
            known = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
            calls.append({"name": block[1], "arguments": own_marks(raw, {
                name: typed(_value(text), known.get(name), schema, steps) for name, text in _parameters(block[2])})})
            continue
        try:
            data, at = json.JSONDecoder().raw_decode(raw, at)
            arguments = data.get("arguments", data.get("parameters")) if isinstance(data, dict) else None
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            if not isinstance(data, dict) or not isinstance(data.get("name"), str) or not isinstance(arguments or {}, dict):
                raise ValueError("no call")
            _storable([data["name"], arguments])
        except (ValueError, RecursionError):
            return calls, False
        calls.append({"name": data["name"], "arguments": own_marks(raw, arguments or {})})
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
