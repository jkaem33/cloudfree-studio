"""A small JSON Schema check for answers of the local API (`response_format: json_schema`).

`check` accepts a schema only if every rule in it can be tested here, so an answer that passed
`validate` really has the promised shape. Notes such as "description" or "format" are ignored,
an unknown or unsupported rule is an error (it names the keyword), never silently skipped.
"""

from __future__ import annotations

import json
import math
from typing import Any, Callable

MAX_DEPTH = 40
# rules and parts of values tested per answer: nested anyOf with $ref can branch endlessly
MAX_STEPS = 200_000
NOTES = {"$schema", "$id", "$comment", "title", "description", "default", "examples", "format", "deprecated",
         "readOnly", "writeOnly"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
LISTS = {"anyOf", "oneOf", "allOf"}
COUNTS = {"minLength", "maxLength", "minItems", "maxItems", "minProperties", "maxProperties"}
LIMITS = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}


class SchemaError(ValueError):
    """The schema cannot be used; the text names the place and the keyword."""


class Mismatch(ValueError):
    """The value does not fit; the text says where and why (the model reads it for its second try)."""


def _is(value: Any, name: str) -> bool:
    if name in ("number", "integer"):
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and (name == "number" or isinstance(value, int) or value.is_integer()))
    return isinstance(value, TYPES[name])


def _key(value: Any, spend: Callable[[int], None] = lambda steps: None) -> Any:
    """Two values have the same key if they are equal in JSON: 1 and 1.0 are, 1 and true are not."""
    spend(1)
    if isinstance(value, list):
        return "list", tuple(_key(item, spend) for item in value)
    if isinstance(value, dict):
        return "dict", frozenset((name, _key(item, spend)) for name, item in value.items())
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    # numbers as text: nobody can choose texts whose hashes collide
    return value if isinstance(value, str) else (type(value), str(value))


def _target(root: Any, ref: Any) -> Any:
    """Only references inside the schema itself ("#", "#/$defs/…")."""
    if not isinstance(ref, str) or not (ref == "#" or ref.startswith("#/")):
        raise SchemaError(f"$ref {ref!r}")
    node = root
    for part in ref.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            raise SchemaError(f"$ref {ref!r}")
        node = node[part]
    return node


def check(schema: Any) -> None:
    """Raises SchemaError if `validate` could not test everything the schema asks for."""
    # a reference may lead to a place that is no rule by itself ("#/default"): its target is
    # checked as well, each once. A list, not recursion: a chain of references can be long
    todo = [(schema, "schema")]
    seen = {id(schema)}
    while todo:
        rule, path = todo.pop()
        for target, place in _check(rule, schema, path, 0):
            if id(target) not in seen:
                seen.add(id(target))
                todo.append((target, place))


def _check(schema: Any, root: Any, path: str, depth: int) -> list[tuple[Any, str]]:
    """Check one rule and the rules inside it; returns the targets of its references."""
    targets: list[tuple[Any, str]] = []
    if isinstance(schema, bool):
        return targets
    if not isinstance(schema, dict) or depth > MAX_DEPTH:
        raise SchemaError(path)

    def number(value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    for key, value in schema.items():
        here = f"{path}.{key}"
        ok = True
        if key in NOTES:
            pass
        elif key == "type":
            names = value if isinstance(value, list) else [value]
            ok = bool(names) and all(isinstance(n, str) and (n in TYPES or n in ("number", "integer")) for n in names)
        elif key in ("properties", "$defs", "definitions"):
            ok = isinstance(value, dict)
            for name, child in value.items() if ok else ():
                targets += _check(child, root, f"{here}.{name}", depth + 1)
        elif key == "required":
            ok = isinstance(value, list) and all(isinstance(n, str) for n in value)
        elif key in ("items", "additionalProperties", "not"):
            targets += _check(value, root, here, depth + 1)
        elif key in LISTS:
            ok = isinstance(value, list) and bool(value)
            for i, child in enumerate(value if ok else ()):
                targets += _check(child, root, f"{here}[{i}]", depth + 1)
        elif key == "$ref":
            targets.append((_target(root, value), here))
        elif key == "enum":
            ok = isinstance(value, list) and bool(value)
        elif key in COUNTS:
            ok = number(value) and value >= 0
        elif key in LIMITS:
            ok = number(value)
        elif key == "uniqueItems":
            ok = isinstance(value, bool)
        elif key != "const":
            ok = False
        if not ok:
            raise SchemaError(here)
    return targets


def validate(value: Any, schema: Any) -> None:
    """Raises Mismatch at the first rule that `value` breaks."""
    steps = trying = 0
    # Worked out once per rule, however often it is tested: the target of its $ref, the keys of its enum
    targets: dict[int, Any] = {}
    allowed: dict[int, set[Any]] = {}

    def spend(count: int) -> None:
        nonlocal steps
        steps += count
        if steps > MAX_STEPS:
            raise RecursionError("schema too complex")

    def fail(path: str, why: str, *shown: Any) -> None:
        if trying:
            raise Mismatch  # nobody reads this text, and `shown` can be long
        raise Mismatch(" ".join([f"{path or 'the value'}: {why}", *(json.dumps(v, ensure_ascii=False) for v in shown)]))

    def fits(item: Any, rule: Any, path: str) -> bool:
        nonlocal trying
        trying += 1
        try:
            test(item, rule, path)
        except Mismatch:
            return False
        finally:
            trying -= 1
        return True

    def one_of(item: Any, values: list[Any]) -> bool:
        if id(values) not in allowed:
            allowed[id(values)] = {_key(v) for v in values}
        return _key(item, spend) in allowed[id(values)]

    def test(item: Any, rule: Any, path: str) -> None:
        spend(1)
        if rule is False:
            fail(path, "not allowed")
        if isinstance(rule, bool):
            return
        if "$ref" in rule:
            if id(rule) not in targets:
                targets[id(rule)] = _target(schema, rule["$ref"])
            test(item, targets[id(rule)], path)
        if "type" in rule:
            names = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
            spend(len(names))
            if not any(_is(item, n) for n in names):
                fail(path, f"must be of type {' or '.join(names)}")
        if "const" in rule and _key(item, spend) != _key(rule["const"], spend):
            fail(path, "must be", rule["const"])
        if "enum" in rule and not one_of(item, rule["enum"]):
            fail(path, "must be one of", rule["enum"])
        for child in rule.get("allOf", ()):
            test(item, child, path)
        if "anyOf" in rule and not any(fits(item, child, path) for child in rule["anyOf"]):
            fail(path, "fits none of the allowed forms (anyOf)")
        if "oneOf" in rule and sum(fits(item, child, path) for child in rule["oneOf"]) != 1:
            fail(path, "must fit exactly one of the allowed forms (oneOf)")
        if "not" in rule and fits(item, rule["not"], path):
            fail(path, "has a form that is not allowed (not)")
        if _is(item, "number"):
            for key, broken in (("minimum", item < rule.get("minimum", item)),
                                ("maximum", item > rule.get("maximum", item)),
                                ("exclusiveMinimum", "exclusiveMinimum" in rule and item <= rule["exclusiveMinimum"]),
                                ("exclusiveMaximum", "exclusiveMaximum" in rule and item >= rule["exclusiveMaximum"])):
                if broken:
                    fail(path, f"breaks {key} {rule[key]}")
        for kind, name in ((str, "Length"), (list, "Items"), (dict, "Properties")):
            if isinstance(item, kind):
                if len(item) < rule.get("min" + name, 0):
                    fail(path, f"breaks min{name} {rule['min' + name]}")
                if len(item) > rule.get("max" + name, len(item)):
                    fail(path, f"breaks max{name} {rule['max' + name]}")
        if isinstance(item, list):
            if rule.get("uniqueItems") and len({_key(child, spend) for child in item}) < len(item):
                fail(path, "has the same item twice")
            if "items" in rule:
                for i, child in enumerate(item):
                    test(child, rule["items"], f"{path}[{i}]")
        if isinstance(item, dict):
            known = rule.get("properties", {})
            spend(len(rule.get("required", ())))
            for name in rule.get("required", ()):
                if name not in item:
                    fail(path, f"“{name}” is missing")
            for name, child in item.items():
                test(child, known.get(name, rule.get("additionalProperties", True)), f"{path}.{name}" if path else name)

    test(value, schema, "")
