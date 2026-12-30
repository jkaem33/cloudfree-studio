"""A workflow from a description: the chat model proposes the steps, the person checks, changes and starts them.

The path lies below `/api/workspace/step`, so it follows the same rule in the security modes (enterprise.blocked).
"""
from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field, ValidationError

from . import i18n
from .local_api import parse_json_answer

i18n.register({
    "workspace.draft.failed": {
        "en": "The model wrote no usable workflow. Describe it more simply, or build it by hand. ({detail})",
        "de": "Das Modell hat keinen brauchbaren Ablauf geschrieben. Beschreib ihn einfacher, oder bau ihn von Hand. ({detail})",
    },
})

MAX_NODES = 16  # as in schedules.Spec and web/src/lib/flow.ts
KINDS = {"ask": "infer", "unique": "unique", "sort": "sortLines", "join": "mergeText", "template": "substitute"}
# Its own short form: a small model gets numbers, conditions and repeats of the editor wrong too easily
PROMPT = """You design a workflow for a text tool. The user describes what should happen. Answer with JSON only:
{"steps": [{"kind": "ask", "instruction": "...", "after": [], "only_if": ""}]}
Steps are numbered from 1 in their order. A step gets the texts of the steps in "after", which must be earlier ones. With an empty "after" it gets the text the user puts in.
Kinds:
- "ask": a language model carries out "instruction" on that text. It sees nothing else, so write the instruction completely.
- "join": puts the texts of several steps together. "unique": removes repeated lines. "sort": sorts the lines. These have an empty instruction.
- "template": the result is "instruction" itself, with {{input}} replaced by the text.
"only_if": the step runs only if its text contains this word; usually "".
Rules: use as few steps as the task needs, at most 16. Do independent parts side by side and join them. Write the instructions in the language of the user. The workflow only turns text into text: it cannot search, open files, send or remember anything, so leave such wishes out."""


class DraftStep(BaseModel):
    kind: Literal["ask", "unique", "sort", "join", "template"] = "ask"
    instruction: str = Field("", max_length=4000)
    after: list[Annotated[int, Field(ge=1, le=MAX_NODES)]] = Field(default_factory=list, max_length=MAX_NODES - 1)
    only_if: str = Field("", max_length=200)


class Draft(BaseModel):
    steps: list[DraftStep] = Field(min_length=1, max_length=MAX_NODES)


class Wish(BaseModel):
    description: str = Field(min_length=1, max_length=4000)


def nodes(answer: str) -> list[dict[str, Any]]:
    """The steps as the editor stores them. ValueError says, in English for the model, what is wrong."""
    text = answer[answer.find("{"):answer.rfind("}") + 1] or answer  # a small model likes to say something around it
    data = json.loads(parse_json_answer(text, "json_object", None))
    try:
        draft = Draft.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise ValueError(f"{'.'.join(map(str, first['loc']))}: {first['msg']}") from None
    result = []
    for number, step in enumerate(draft.steps, 1):
        parents = list(dict.fromkeys(step.after))
        if any(parent >= number for parent in parents):
            raise ValueError(f"step {number}: \"after\" may only name earlier steps")
        if step.kind in ("ask", "template") and not step.instruction.strip():
            raise ValueError(f"step {number}: the instruction is missing")
        result.append({"id": number, "parents": parents, "kind": KINDS[step.kind],
                       "instruction": step.instruction.strip() if step.kind in ("ask", "template") else "",
                       "condition": step.only_if.strip(), "invert": False, "repeat": 1, "retries": 0})
    return result


def register(app, infer):
    @app.post("/api/workspace/step/draft")
    async def draft(body: Wish, request: Request):
        wish, answer, problem = body.description.strip(), "", ""
        for again in (False, True):
            text = f"{wish}\n\nYour first answer was not usable: {problem[:300]}\n{answer[:8000]}\n\nReturn only the corrected JSON." \
                if again else wish
            response = await infer(PROMPT, text, "praezise", request)
            if isinstance(response, Response):
                return response  # the person has left
            answer = response["text"]
            try:
                return {"nodes": nodes(answer), "model": response["model"]}
            except ValueError as exc:
                problem = str(exc)
        raise HTTPException(422, i18n.msg("workspace.draft.failed", detail=problem[:200]))
