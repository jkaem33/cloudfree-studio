"""The local API in the form of Anthropic's Messages API, for programs such as Claude Code.

`POST /v1/messages` (one response or server-sent events) and `POST /v1/messages/count_tokens`.
Same switch, token, limits, queue and run as `/v1/chat/completions` (local_api.py), only another
shape: a request is translated into the same internal messages and tools, the answer into content
blocks. Every model name is accepted; the active chat model answers and is named in the response.

What this form can ask for and Studio cannot give is refused with the reason (pictures, documents,
tools that run at Anthropic), what only tunes the answer is ignored (`top_p`, `stop_sequences`,
`metadata`, `cache_control`, beta headers). Errors have the Anthropic shape.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import api_tools, i18n, local_api
from .documents import estimate_tokens
from .i18n import msg
from .local_api import MAX_NEW_TOKENS, Answer, ApiError, LocalApi, _invalid
from .security import anthropic_error_payload

i18n.register({
    "anthropic.block": {
        "en": "Content of the type “{kind}” is not supported. Studio takes text, tool_use, tool_result and thinking here.",
        "de": "Inhalt vom Typ „{kind}“ wird nicht unterstützt. Studio nimmt hier text, tool_use, tool_result und thinking.",
    },
    "anthropic.server_tool": {
        "en": "The tool “{kind}” runs at Anthropic and does not exist here. Send only tools with a name and an input_schema.",
        "de": "Das Werkzeug „{kind}“ läuft bei Anthropic und gibt es hier nicht. Schick nur Werkzeuge mit Name und input_schema.",
    },
    "anthropic.too_long": {
        # Agents look for the English words to know that they have to shorten the conversation
        "en": "prompt is too long: {need} tokens > {limit} maximum",
        "de": "prompt is too long: {need} tokens > {limit} maximum (die Unterhaltung passt nicht in den Kontext des Modells)",
    },
    "anthropic.format": {
        "en": "“output_config.format” works only without streaming and without tools.",
        "de": "„output_config.format“ geht nur ohne Streaming und ohne Werkzeuge.",
    },
})

STOP_REASONS = {"length": "max_tokens"}
SIGNATURE = "cloudfree-studio"  # thinking blocks need one; Studio neither signs nor checks them
# Claude Code puts a line for the billing at Anthropic first. It changes with every request, so
# nothing behind it could be found in the prompt cache again.
BILLING = "x-anthropic-billing-header:"


# ---- request --------------------------------------------------------------------------------
def _blocks(content: Any, param: str = "messages") -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if not isinstance(content, list) or not all(isinstance(b, dict) for b in content):
        raise _invalid(msg("localapi.field.content"), param)
    return content


def _text(block: dict[str, Any], param: str = "messages") -> str:
    kind = block.get("type")
    if kind != "text":
        if kind in ("image", "document"):
            raise ApiError(400, "unsupported_content", msg("localapi.unsupported_content"), param=param)
        raise ApiError(400, "unsupported_content", msg("anthropic.block", kind=str(kind)[:60]), param=param)
    if not isinstance(block.get("text"), str):
        raise _invalid(msg("localapi.field.content"), param)
    return block["text"]


def parse_messages(system: Any, raw: Any) -> list[dict[str, Any]]:
    """`system` and `messages` in the internal form of local_api.parse_messages."""
    if not isinstance(raw, list) or not raw:
        raise _invalid(msg("localapi.field.messages"), "messages")
    if len(raw) > local_api.MAX_MESSAGES:
        raise _invalid(msg("localapi.field.too_many", n=local_api.MAX_MESSAGES), "messages")
    head = [] if system is None else [_text(b, "system") for b in _blocks(system, "system")]
    head = [text for text in head if text.strip() and not text.startswith(BILLING)]
    out: list[dict[str, Any]] = [{"role": "system", "content": "\n\n".join(head)}] if head else []
    for item in raw:
        role = item.get("role") if isinstance(item, dict) else None
        if role not in ("user", "assistant", "system"):
            raise _invalid(msg("localapi.field.role"), "messages")
        texts: list[str] = []
        thoughts: list[str] = []
        calls: list[dict[str, Any]] = []
        for block in _blocks(item.get("content")):
            kind = block.get("type")
            if role == "user" and kind == "tool_result":
                inner = block.get("content")
                text = "" if inner is None else "\n".join(_text(b) for b in _blocks(inner))
                if block.get("is_error") is True:
                    text = f"Error: {text}" if text else "Error"
                out.append({"role": "tool", "content": text,
                            **({"tool_call_id": block["tool_use_id"]} if isinstance(block.get("tool_use_id"), str) else {})})
            elif role == "assistant" and kind == "tool_use":
                try:
                    calls.append(api_tools.history_call(block.get("name"), block.get("input"), block.get("id")))
                except ValueError as exc:
                    raise _invalid(str(exc), "messages") from None
            elif role == "assistant" and kind in ("thinking", "redacted_thinking"):
                if isinstance(block.get("thinking"), str) and block["thinking"].strip():
                    thoughts.append(block["thinking"].strip())
            else:
                texts.append(_text(block))
        if texts or calls or role != "user" or item.get("content") in ("", []):
            message: dict[str, Any] = {"role": role, "content": "\n".join(texts)}
            if calls:
                message["tool_calls"] = calls
            if thoughts:
                message["reasoning_content"] = "\n\n".join(thoughts)
            out.append(message)
    # A last message of the assistant would be the start of the answer: the templates begin a new one instead
    return local_api.in_order(out)


def parse_tools(body: dict[str, Any]) -> tuple[list[dict[str, Any]], str, bool]:
    raw = body.get("tools") or []
    if not isinstance(raw, list) or len(raw) > api_tools.MAX_TOOLS or not all(isinstance(t, dict) for t in raw):
        raise _invalid(msg("localapi.tools.list", n=api_tools.MAX_TOOLS), "tools")
    server = next((t for t in raw if t.get("type") not in (None, "custom")), None)
    if server is not None:
        raise _invalid(msg("anthropic.server_tool", kind=str(server.get("type"))[:60]), "tools")
    try:
        tools = api_tools.check_tools([api_tools.tool(t.get("name"), t.get("description"), t.get("input_schema")) for t in raw])
    except ValueError as exc:
        raise _invalid(str(exc), "tools") from None
    choice = body.get("tool_choice") or {"type": "auto"}
    kind = choice.get("type") if isinstance(choice, dict) else None
    parallel = not (isinstance(choice, dict) and choice.get("disable_parallel_tool_use") is True)
    if kind in ("auto", "none"):
        return tools, kind, parallel
    if kind == "any" and tools:
        return tools, "required", parallel
    if kind == "tool" and any(t["function"]["name"] == choice.get("name") for t in tools):
        return tools, f"={choice['name']}", parallel
    raise _invalid(msg("localapi.tools.choice"), "tool_choice")


def parse_request(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _invalid(msg("localapi.field.json"))
    messages = parse_messages(body.get("system"), body.get("messages"))
    tools, choice, parallel = parse_tools(body)
    stream = local_api._flag(body.get("stream"), "stream") or False
    limit = local_api._number(body, "max_tokens")
    if limit is not None and limit < 1:
        raise _invalid(msg("localapi.field.number", name="max_tokens"), "max_tokens")
    thinking = body.get("thinking")
    config = body.get("output_config")
    wanted = config.get("format") if isinstance(config, dict) else None
    fmt, schema = "text", None
    if wanted is not None:
        if stream or tools:
            raise _invalid(msg("anthropic.format"), "output_config")
        wrapped = {"type": "json_schema", "json_schema": wanted} if isinstance(wanted, dict) else wanted
        fmt, schema = local_api.parse_format(wrapped)
        local_api.ask_for_json(messages, fmt, schema)
    return {
        "messages": messages,
        "stream": stream,
        "format": fmt,
        "schema": schema,
        "max_tokens": int(min(limit, MAX_NEW_TOKENS)) if limit is not None else MAX_NEW_TOKENS,
        # Agents ask for 32,000 tokens and more as a matter of course
        "flexible": True,
        # "adaptive" leaves it to the model. A small local model is quicker and good enough without it.
        "thinking": isinstance(thinking, dict) and thinking.get("type") == "enabled" and choice in ("none", "auto"),
        "profile": local_api.profile_for(local_api._number(body, "temperature")),
        "tools": tools if choice != "none" else [],
        "choice": choice,
        "parallel": parallel,
    }


def count_tokens(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> int:
    """An estimate, the same one that decides whether a request fits. It loads no model."""
    return estimate_tokens(local_api.message_chars(messages, tools)) + 16 * len(messages)


# ---- answer ---------------------------------------------------------------------------------
def error_response(exc: ApiError) -> JSONResponse:
    message = exc.message
    if exc.tokens:
        message = msg("anthropic.too_long", need=exc.tokens[0], limit=exc.tokens[1])
    return JSONResponse(anthropic_error_payload(exc.status, message), status_code=exc.status,
                        headers={"Cache-Control": "no-store", **exc.headers})


def _usage(stats: dict[str, Any]) -> dict[str, int]:
    whole = local_api._usage(stats)
    cached = whole.get("prompt_tokens_details", {}).get("cached_tokens", 0)
    return {"input_tokens": whole["prompt_tokens"] - cached, "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": cached, "output_tokens": whole["completion_tokens"]}


def _stop_reason(calls: list[dict[str, Any]], stats: dict[str, Any]) -> str:
    return "tool_use" if calls else STOP_REASONS.get(str(stats.get("finish_reason")), "end_turn")


def _message(model: str, content: list[dict[str, Any]], reason: str | None, usage: dict[str, int]) -> dict[str, Any]:
    return {"id": "msg_" + secrets.token_hex(12), "type": "message", "role": "assistant", "model": model,
            "content": content, "stop_reason": reason, "stop_sequence": None, "usage": usage}


def _event(name: str, **data: Any) -> bytes:
    return f"event: {name}\ndata: {json.dumps({'type': name, **data}, ensure_ascii=False)}\n\n".encode()


async def _stream(job: Answer, tokens: int) -> AsyncIterator[bytes]:
    """The events of the Messages API. `ping` while the model loads, reads or writes a tool call."""
    run, queue = job.run, job.queue
    stats: dict[str, Any] = {}
    index, kind, finished = -1, "", False
    usage = {"input_tokens": tokens, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}

    def close() -> list[bytes]:
        if not kind:
            return []
        end = [_event("content_block_delta", index=index, delta={"type": "signature_delta", "signature": SIGNATURE})] if kind == "thinking" else []
        return [*end, _event("content_block_stop", index=index)]

    try:
        yield _event("message_start", message=_message(job.model, [], None, usage))
        yield _event("ping")
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), local_api.PING_SECONDS)
            except asyncio.TimeoutError:
                yield _event("ping")
                continue
            if item is None:
                break
            event, data = item
            if event in ("token", "thinking") and data.get("text"):
                now = "text" if event == "token" else "thinking"
                if now != kind:
                    for part in close():
                        yield part
                    index, kind = index + 1, now
                    block = {"type": "text", "text": ""} if now == "text" else {"type": "thinking", "thinking": "", "signature": ""}
                    yield _event("content_block_start", index=index, content_block=block)
                yield _event("content_block_delta", index=index, delta={"type": f"{now}_delta", now: str(data["text"])})
            elif event == "done":
                stats = data.get("stats") or {}
            elif event == "error":
                raise local_api._run_error(data)
        for part in close():
            yield part
        kind = ""
        local_api.check_complete(stats)
        calls = local_api.finished_calls(job.plan, stats, "toolu_")
        for call in calls:
            index += 1
            yield _event("content_block_start", index=index,
                         content_block={"type": "tool_use", "id": call["id"], "name": call["name"], "input": {}})
            yield _event("content_block_delta", index=index, delta={
                "type": "input_json_delta", "partial_json": json.dumps(call["arguments"], ensure_ascii=False)})
            yield _event("content_block_stop", index=index)
        yield _event("message_delta", delta={"stop_reason": _stop_reason(calls, stats), "stop_sequence": None}, usage=_usage(stats))
        yield _event("message_stop")
        finished = True
    except ApiError as exc:
        yield _event("error", error=anthropic_error_payload(exc.status, exc.message)["error"])
        finished = True
    finally:
        if not finished or not run.finished:
            run.request_stop()  # the program went away, or the stream broke
        job.pump.cancel()
        job.release()


# ---- routes ---------------------------------------------------------------------------------
def register(app: FastAPI, api: LocalApi) -> None:
    def logged(request: Request, status: int, started: float) -> None:
        local_api.log.info("Local API %s %s -> %d (%.2f s)", request.method, request.url.path, status, time.monotonic() - started)

    @app.post("/v1/messages")
    async def v1_messages(request: Request):
        started = time.monotonic()
        try:
            api.authorize(request)
            req = parse_request(await local_api.read_body(request))
            req["max_tokens"] = api.check_model(req["messages"], req["max_tokens"], tools=req["tools"], flexible=True)
            api.slot()
        except ApiError as exc:
            logged(request, exc.status, started)
            return error_response(exc)
        job = Answer(api, req)
        if req["stream"]:
            logged(request, 200, started)
            return StreamingResponse(_stream(job, count_tokens(req["messages"], req["tools"])), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        try:
            result = await local_api._collect(request, job.run, job.queue, job.pump)
            if result is not None and req["format"] != "text":
                result = await local_api._structured(api, request, req, result, job.start)
            if result is None:  # the program is gone
                logged(request, 499, started)
                return JSONResponse({}, status_code=499)
            answer, thought, stats = result
            local_api.check_complete(stats)
            calls = local_api.finished_calls(job.plan, stats, "toolu_")
        except ApiError as exc:
            logged(request, exc.status, started)
            return error_response(exc)
        finally:
            job.release()
        content: list[dict[str, Any]] = []
        if thought:
            content.append({"type": "thinking", "thinking": thought, "signature": SIGNATURE})
        if answer or not calls:
            content.append({"type": "text", "text": answer})
        content += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]} for c in calls]
        logged(request, 200, started)
        return JSONResponse(_message(job.model, content, _stop_reason(calls, stats), _usage(stats)),
                            headers={"Cache-Control": "no-store"})

    @app.post("/v1/messages/count_tokens")
    async def v1_count(request: Request):
        try:
            api.authorize(request)
            body = await local_api.read_body(request)
            if not isinstance(body, dict):
                raise _invalid(msg("localapi.field.json"))
            tokens = count_tokens(parse_messages(body.get("system"), body.get("messages")), parse_tools(body)[0])
        except ApiError as exc:
            return error_response(exc)
        return JSONResponse({"input_tokens": tokens}, headers={"Cache-Control": "no-store"})
