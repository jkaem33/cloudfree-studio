"""Local OpenAI-compatible API on this computer (opt-in, off by default).

Settings › Local API switches it on. Then programs on this computer (curl, editors such as
Continue or Zed, scripts with the `openai` client) can talk to the active chat model at
`http://127.0.0.1:<port>/v1` with a Bearer token:

- `GET /v1/models`: the active chat model (and the embedding model, if one is installed).
- `POST /v1/chat/completions`: streaming (SSE) and non-streaming, roles system, user,
  assistant (text only). The answer runs through the same path as a chat answer
  (`Assistant.start_api`): it waits for a running image job (workbench), loads the model
  under the usual rules (load gate, small models out first), keeps the computer awake and
  lets the model unload after the idle time. No chat is saved, no base instruction is added.
  Structured output (`response_format` json_object or json_schema, without streaming): the
  model is only asked for JSON, nothing forces it while it writes. The finished answer is
  checked (json_schema.py), a wrong one goes back to the model once; what is still wrong is
  an error 422. So a 200 always holds valid JSON that fits the schema.
- `POST /v1/embeddings`: only if an embedding model for knowledge is installed.

Protection, besides loopback binding and the Host check (security.py):
- Off: every `/v1` path answers 404, as if it did not exist.
- Token: `cfs_` + 32 random bytes (urlsafe base64), stored in plain text in
  `data/local-api.json` (0600) so Settings can show and copy it; compared in constant time;
  never in the export ZIP, the diagnostics or logs. Regenerating invalidates the old one at once.
- Browsers are refused (any Origin, Sec-Fetch-Site other than "none", any Sec-Fetch-Mode,
  OPTIONS: 403, no CORS headers), so no web page can use the API, not even with the token.
- Limits: 60 requests per minute, 1 MiB per request, at most 8192 new tokens and 256
  messages per request, one answer at a time plus two waiting, more than 10 failed
  authentications per minute lock the API for 60 s.

Errors have the OpenAI shape `{"error": {"message", "type", "code", "param"}}`, the message
in the request language (header `X-Cloudfree-Lang`, else the stored UI language). Logs hold
only method, path, status and duration.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import secrets
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, StrictBool

from . import enterprise, i18n, json_schema
from .config import MODEL_NAME
from .documents import estimate_tokens
from .i18n import msg
from .llm import MAX_TOKENS
from .security import api_error_payload
from .storage import read_json, write_json

log = logging.getLogger("studio.local_api")

TOKEN_PREFIX = "cfs_"
REQUESTS_PER_MINUTE = 60
MAX_BODY_BYTES = 1024 * 1024
MAX_NEW_TOKENS = MAX_TOKENS
MAX_MESSAGES = 256
MAX_RUNNING = 1
MAX_WAITING = 2
FAILED_AUTH_LIMIT = 10
LOCKOUT_SECONDS = 60.0
WINDOW_SECONDS = 60.0
PING_SECONDS = 15.0
DISCONNECT_POLL_SECONDS = 0.25
MAX_EMBED_INPUTS = 64
MAX_EMBED_CHARS = 8000
LIMITS = {
    "requests_per_minute": REQUESTS_PER_MINUTE,
    "max_body_bytes": MAX_BODY_BYTES,
    "max_tokens": MAX_NEW_TOKENS,
    "max_messages": MAX_MESSAGES,
    "max_waiting": MAX_WAITING,
}

i18n.register({
    "localapi.format": {
        "en": "“response_format” must be text, json_object or json_schema; JSON only without streaming.",
        "de": "„response_format“ muss text, json_object oder json_schema sein; JSON nur ohne Streaming.",
    },
    "localapi.schema": {
        "en": "This JSON schema cannot be checked here, because of: {place}",
        "de": "Dieses JSON-Schema lässt sich hier nicht prüfen, wegen: {place}",
    },
    "localapi.tools": {
        "en": "The local API cannot call tools. Send the request without “{name}”.",
        "de": "Die lokale API kann keine Werkzeuge aufrufen. Schick die Anfrage ohne „{name}“.",
    },
    "localapi.cut_output": {
        "en": "The answer reached max_tokens ({n}), so the JSON is incomplete. Raise max_tokens or ask for less.",
        "de": "Die Antwort hat max_tokens ({n}) erreicht, das JSON ist deshalb unvollständig. Erhöhe max_tokens oder "
              "frag nach weniger.",
    },
    "localapi.bad_schema_output": {
        "en": "The model did not return JSON that fits the schema, not even in a second try ({detail}). "
              "Retry or switch models.",
        "de": "Das Modell hat auch im zweiten Versuch kein JSON geliefert, das zum Schema passt ({detail}). "
              "Wiederhole die Anfrage oder wechsle das Modell.",
    },
    "localapi.bad_output": {
        "en": "The model did not return a valid JSON object, not even in a second try. Retry or switch models.",
        "de": "Das Modell hat auch im zweiten Versuch kein gültiges JSON-Objekt geliefert. Wiederhole die Anfrage "
              "oder wechsle das Modell.",
    },
    "localapi.no_token": {"en": "No token exists yet. Switch the local API on first.",
                          "de": "Es gibt noch keinen Token. Schalte die lokale API zuerst ein."},
    "localapi.invalid_key": {
        "en": "Missing or wrong token. Send it as “Authorization: Bearer <token>” (Settings › Local API).",
        "de": "Token fehlt oder ist falsch. Schick ihn als „Authorization: Bearer <token>“ (Einstellungen › Lokale API).",
    },
    "localapi.browser_request": {
        "en": "The local API is for programs on this computer, not for web pages in a browser.",
        "de": "Die lokale API ist für Programme auf diesem Computer, nicht für Webseiten im Browser.",
    },
    "localapi.not_enabled": {
        "en": "Not found. (Is the local API switched on in Settings › Local API?)",
        "de": "Nicht gefunden. (Ist die lokale API unter Einstellungen › Lokale API eingeschaltet?)",
    },
    "localapi.invalid_request": {"en": "Invalid request: {detail}", "de": "Ungültige Anfrage: {detail}"},
    "localapi.unsupported_content": {
        "en": "Only text is supported in messages (no images, audio or files).",
        "de": "In Nachrichten wird nur Text unterstützt (keine Bilder, kein Audio, keine Dateien).",
    },
    "localapi.too_large": {"en": "The request is too large (at most 1 MiB).", "de": "Die Anfrage ist zu groß (höchstens 1 MiB)."},
    "localapi.rate_limited": {
        "en": "Too many requests. Wait a moment and try again.",
        "de": "Zu viele Anfragen. Warte einen Moment und versuch es noch einmal.",
    },
    "localapi.locked": {
        "en": "Too many wrong tokens. The local API is locked for a minute.",
        "de": "Zu viele falsche Token. Die lokale API ist für eine Minute gesperrt.",
    },
    "localapi.busy": {
        "en": "Studio is already answering one request and two are waiting. Try again shortly.",
        "de": "Studio beantwortet schon eine Anfrage und zwei warten. Versuch es gleich noch einmal.",
    },
    "localapi.no_model": {
        "en": "No chat model is installed. Add one in Settings › Models.",
        "de": "Es ist kein Chatmodell installiert. Füg unter Einstellungen › Modelle eins hinzu.",
    },
    "localapi.model_blocked": {
        "en": "The model cannot be loaded right now: {reason}",
        "de": "Das Modell lässt sich gerade nicht laden: {reason}",
    },
    "localapi.n_unsupported": {"en": "Only n = 1 is supported.", "de": "Nur n = 1 wird unterstützt."},
    "localapi.unmet": {
        "en": "“{name}” is not supported: Studio answers with plain text and gives no token probabilities.",
        "de": "„{name}“ wird nicht unterstützt: Studio antwortet mit reinem Text und nennt keine Token-Wahrscheinlichkeiten.",
    },
    "localapi.unmet_bias": {
        "en": "“{name}” is not supported: Studio cannot favor or forbid single tokens.",
        "de": "„{name}“ wird nicht unterstützt: Studio kann einzelne Token nicht bevorzugen oder verbieten.",
    },
    "localapi.context_too_long": {
        "en": "The messages and the answer do not fit into the model's context ({limit} tokens).",
        "de": "Nachrichten und Antwort passen nicht in den Kontext des Modells ({limit} Token).",
    },
    "localapi.failed": {"en": "The answer failed: {detail}", "de": "Die Antwort ist fehlgeschlagen: {detail}"},
    "localapi.not_found": {"en": "Unknown path in the local API.", "de": "Unbekannter Pfad in der lokalen API."},
    "localapi.no_embeddings": {
        "en": "No embedding model is installed (Settings › Models › Knowledge).",
        "de": "Es ist kein Embedding-Modell installiert (Einstellungen › Modelle › Wissen).",
    },
    "localapi.field.messages": {"en": "“messages” must be a non-empty list.", "de": "„messages“ muss eine nicht leere Liste sein."},
    "localapi.field.role": {
        "en": "“role” must be system, user or assistant.",
        "de": "„role“ muss system, user oder assistant sein.",
    },
    "localapi.field.content": {"en": "“content” must be text.", "de": "„content“ muss Text sein."},
    "localapi.field.too_many": {"en": "At most {n} messages.", "de": "Höchstens {n} Nachrichten."},
    "localapi.field.json": {"en": "The body must be a JSON object.", "de": "Der Inhalt muss ein JSON-Objekt sein."},
    "localapi.field.number": {"en": "“{name}” must be a number.", "de": "„{name}“ muss eine Zahl sein."},
    "localapi.field.bool": {"en": "“{name}” must be true or false.", "de": "„{name}“ muss true oder false sein."},
    "localapi.field.no_user": {"en": "At least one user message is needed.", "de": "Mindestens eine user-Nachricht ist nötig."},
    "localapi.field.input": {
        "en": "“input” must be a text or a list of at most {n} texts.",
        "de": "„input“ muss ein Text oder eine Liste mit höchstens {n} Texten sein.",
    },
})


# ---- storage --------------------------------------------------------------------------------
def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class LocalApiStore:
    """`data/local-api.json` (legacy `daten/lokale-api.json`), 0600: {enabled, token, created_at}."""

    def __init__(self, path: os.PathLike[str] | str) -> None:
        from pathlib import Path

        self.path = Path(path)
        raw = read_json(self.path, {})
        raw = raw if isinstance(raw, dict) else {}
        token = raw.get("token")
        self.token: str | None = token if isinstance(token, str) and token.startswith(TOKEN_PREFIX) else None
        self.enabled = bool(raw.get("enabled")) and self.token is not None
        created = raw.get("created_at")
        self.created_at: str | None = created if isinstance(created, str) else None
        self._tighten()

    def _tighten(self) -> None:
        """An older or copied file readable by others: owner only."""
        if os.name != "posix":
            return
        try:
            if self.path.exists() and (self.path.stat().st_mode & 0o077):
                os.chmod(self.path, 0o600)
        except OSError:
            log.warning("Could not restrict the permissions of the local API file")

    def save(self) -> None:
        write_json(self.path, {"enabled": self.enabled, "token": self.token, "created_at": self.created_at},
                   mode=0o600)

    def set_enabled(self, enabled: bool) -> None:
        if enabled and self.token is None:
            self.token = new_token()
            self.created_at = _now_iso()
        self.enabled = bool(enabled)
        self.save()

    def regenerate(self) -> str:
        self.token = new_token()
        self.created_at = _now_iso()
        self.save()
        return self.token

    def matches(self, given: str | None) -> bool:
        token = self.token
        if not token or not given:
            return False
        return secrets.compare_digest(given.encode("utf-8", "replace"), token.encode("utf-8"))

    def hint(self) -> str | None:
        return f"{TOKEN_PREFIX}…{self.token[-4:]}" if self.token else None


# ---- limits ---------------------------------------------------------------------------------
class Guard:
    """Requests per minute, failed authentications and the lockout after too many."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.requests: deque[float] = deque()
        self.failures: deque[float] = deque()
        self.locked_until = 0.0

    def _trim(self, q: deque[float], now: float) -> None:
        while q and now - q[0] >= WINDOW_SECONDS:
            q.popleft()

    def locked(self) -> float | None:
        """Seconds until the lockout ends, None if not locked."""
        now = self.clock()
        return self.locked_until - now if now < self.locked_until else None

    def failed(self) -> None:
        now = self.clock()
        self._trim(self.failures, now)
        self.failures.append(now)
        if len(self.failures) > FAILED_AUTH_LIMIT:
            self.locked_until = now + LOCKOUT_SECONDS
            self.failures.clear()
            log.warning("Local API: too many failed authentications, locked for %d s", LOCKOUT_SECONDS)

    def take(self) -> float | None:
        """Count one request; seconds to wait if the minute budget is used up."""
        now = self.clock()
        self._trim(self.requests, now)
        if len(self.requests) >= REQUESTS_PER_MINUTE:
            return max(1.0, WINDOW_SECONDS - (now - self.requests[0]))
        self.requests.append(now)
        return None


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, *, param: str | None = None,
                 headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.param = param
        self.headers = headers or {}

    def response(self) -> JSONResponse:
        return JSONResponse(api_error_payload(self.status, self.message, self.code, self.param),
                            status_code=self.status, headers={"Cache-Control": "no-store", **self.headers})


def _invalid(detail: str, param: str | None = None) -> ApiError:
    return ApiError(400, "invalid_request", msg("localapi.invalid_request", detail=detail), param=param)


# ---- request parsing ------------------------------------------------------------------------
def parse_messages(raw: Any) -> list[dict[str, str]]:
    """OpenAI messages -> [{"role", "content"}] (text only)."""
    if not isinstance(raw, list) or not raw:
        raise _invalid(msg("localapi.field.messages"), "messages")
    if len(raw) > MAX_MESSAGES:
        raise _invalid(msg("localapi.field.too_many", n=MAX_MESSAGES), "messages")
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise _invalid(msg("localapi.field.messages"), "messages")
        role = item.get("role")
        if role == "developer":  # newer OpenAI name for the system message
            role = "system"
        if role not in ("system", "user", "assistant"):
            raise _invalid(msg("localapi.field.role"), "messages")
        content = item.get("content")
        if content is None and role == "assistant":
            content = ""
        if isinstance(content, list):
            texts: list[str] = []
            for part in content:
                if not isinstance(part, dict):
                    raise _invalid(msg("localapi.field.content"), "messages")
                kind = part.get("type")
                if kind == "text" and isinstance(part.get("text"), str):
                    texts.append(part["text"])
                elif kind in ("text",):
                    raise _invalid(msg("localapi.field.content"), "messages")
                else:
                    raise ApiError(400, "unsupported_content", msg("localapi.unsupported_content"), param="messages")
            content = "\n".join(texts)
        if not isinstance(content, str):
            raise _invalid(msg("localapi.field.content"), "messages")
        out.append({"role": role, "content": content})
    if not any(m["role"] == "user" for m in out):
        raise _invalid(msg("localapi.field.no_user"), "messages")
    return out


async def read_body(request: Request) -> Any:
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise ApiError(413, "too_large", msg("localapi.too_large"))
    try:
        return json.loads(raw.decode("utf-8")) if raw else None
    except (ValueError, RecursionError):  # RecursionError: thousands of nested brackets
        raise _invalid(msg("localapi.field.json")) from None


def _number(body: dict[str, Any], name: str) -> float | None:
    value = body.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _invalid(msg("localapi.field.number", name=name), name)
    try:
        number = float(value)
    except OverflowError:  # an integer with hundreds of digits
        number = math.inf
    if not math.isfinite(number):
        raise _invalid(msg("localapi.field.number", name=name), name)
    return number


def _flag(value: Any, name: str) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise _invalid(msg("localapi.field.bool", name=name), name)
    return value


def profile_for(temperature: float | None) -> str:
    """temperature <= 0.4: precise, >= 0.9: creative, else normal (Studio's answer styles)."""
    if temperature is None:
        return "normal"
    if temperature <= 0.4:
        return "praezise"
    if temperature >= 0.9:
        return "kreativ"
    return "normal"


def parse_format(raw: Any) -> tuple[str, Any]:
    """`response_format` -> (type, schema or None)."""
    fmt = raw or {"type": "text"}
    if fmt == {"type": "text"} or fmt == {"type": "json_object"}:
        return fmt["type"], None
    wrapper = fmt.get("json_schema") if isinstance(fmt, dict) and fmt.get("type") == "json_schema" else None
    if not isinstance(wrapper, dict) or "schema" not in wrapper:
        raise _invalid(msg("localapi.format"), "response_format")
    schema = wrapper["schema"]
    try:
        json_schema.check(schema)
    except json_schema.SchemaError as exc:
        raise _invalid(msg("localapi.schema", place=str(exc)[:200]), "response_format") from None
    return "json_schema", schema


def check_no_tools(body: dict[str, Any]) -> None:
    """Refuse what would need a tool call. Many clients always send an empty list or "none"."""
    for name in ("tools", "functions"):
        if body.get(name):
            raise _invalid(msg("localapi.tools", name=name), name)
    for name in ("tool_choice", "function_call"):
        if body.get(name) not in (None, "none", "auto"):
            raise _invalid(msg("localapi.tools", name=name), name)


def check_no_unmet(body: dict[str, Any]) -> None:
    """Refuse what the answer could not contain. An empty or switched-off value asks for nothing."""
    for name in ("logprobs", "top_logprobs", "logit_bias", "audio"):
        if body.get(name):
            raise _invalid(msg("localapi.unmet_bias" if name == "logit_bias" else "localapi.unmet", name=name), name)
    if body.get("modalities") not in (None, [], ["text"]):
        raise _invalid(msg("localapi.unmet", name="modalities"), "modalities")


def parse_json_answer(answer: str, kind: str, schema: Any) -> str:
    """The answer as plain JSON text, without one code fence around it. ValueError says what is wrong."""
    fenced = re.fullmatch(r"```[\w-]*[ \t]*\n(.*?)\n?[ \t]*```", answer.strip(), re.DOTALL)
    text = fenced[1].strip() if fenced else answer.strip()

    def constant(name: str) -> None:
        raise ValueError(f"{name} is not JSON")

    try:
        parsed = json.loads(text, parse_constant=constant)
        json.dumps(parsed, allow_nan=False)  # 1e999 becomes infinite
        if kind == "json_schema":
            json_schema.validate(parsed, schema)
        elif not isinstance(parsed, dict):
            raise ValueError("not a JSON object")
    except RecursionError:
        raise ValueError("nested too deeply") from None
    return text


def parse_completion(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _invalid(msg("localapi.field.json"))
    messages = parse_messages(body.get("messages"))
    n = _number(body, "n")
    if n is not None and n != 1:
        raise ApiError(400, "n_unsupported", msg("localapi.n_unsupported"), param="n")
    stream = _flag(body.get("stream"), "stream") or False
    check_no_tools(body)
    check_no_unmet(body)
    fmt, schema = parse_format(body.get("response_format"))
    if stream and fmt != "text":
        raise _invalid(msg("localapi.format"), "response_format")
    if fmt != "text":
        instruction = "Return only a valid JSON object without markdown or commentary."
        if fmt == "json_schema":
            instruction = ("Return only JSON that fits this JSON Schema, without markdown or commentary:\n"
                           + json.dumps(schema, ensure_ascii=False))
        if messages[0]["role"] == "system":
            messages[0]["content"] += "\n" + instruction
        else:
            messages.insert(0, {"role": "system", "content": instruction})
    options = body.get("stream_options")
    include_usage = bool(isinstance(options, dict) and options.get("include_usage") is True)
    limit = _number(body, "max_completion_tokens")
    if limit is None:
        limit = _number(body, "max_tokens")
    if limit is not None and limit < 1:
        raise _invalid(msg("localapi.field.number", name="max_tokens"), "max_tokens")
    thinking = _flag(body.get("reasoning"), "reasoning")
    kwargs = body.get("chat_template_kwargs")
    if thinking is None and isinstance(kwargs, dict):
        thinking = _flag(kwargs.get("enable_thinking"), "enable_thinking")
    temperature = _number(body, "temperature")
    return {
        "messages": messages,
        "stream": stream,
        "include_usage": include_usage,
        "format": fmt,
        "schema": schema,
        "max_tokens": int(min(limit, MAX_NEW_TOKENS)) if limit is not None else MAX_NEW_TOKENS,
        "thinking": bool(thinking),
        "profile": profile_for(temperature),
    }


# ---- service --------------------------------------------------------------------------------
class LocalApi:
    def __init__(self, studio: Any, store: LocalApiStore, clock: Callable[[], float] = time.monotonic) -> None:
        self.studio = studio
        self.store = store
        self.guard = Guard(clock)
        self.active = 0
        self.requests = 0
        self.last_at: str | None = None

    # -- UI --
    def model_name(self) -> str | None:
        models = getattr(self.studio, "models", None)
        active = getattr(models, "active_chat", None) if models is not None else None
        if active:
            return str(active)
        name = self.studio.llm.model_name
        return str(name) if name else MODEL_NAME

    def embeddings_available(self) -> bool:
        service = getattr(self.studio, "einbettung", None)
        return bool(service is not None and service.available)

    def view(self) -> dict[str, Any]:
        port = self.studio.settings.port
        return {
            "enabled": self.store.enabled,
            "has_token": self.store.token is not None,
            "token_hint": self.store.hint(),
            "base_url": f"http://127.0.0.1:{port}/v1",
            "model": self.model_name(),
            "embeddings": self.embeddings_available(),
            "limits": dict(LIMITS),
            "stats": {"requests": self.requests, "last_at": self.last_at, "active": self.active},
        }

    def status_view(self) -> dict[str, Any]:
        # Offline and Enterprise block /v1 (enterprise.blocked), whatever the switch says
        return {"enabled": self.store.enabled and not enterprise.enabled(), "active": self.active}

    # -- checks --
    def authorize(self, request: Request) -> None:
        """Enabled, not locked, Bearer token right, minute budget left (in this order)."""
        if not self.store.enabled:
            raise ApiError(404, "not_enabled", msg("localapi.not_enabled"))
        wait = self.guard.locked()
        if wait is not None:
            raise ApiError(429, "rate_limited", msg("localapi.locked"),
                           headers={"Retry-After": str(max(1, int(wait + 0.999)))})
        header = request.headers.get("authorization") or ""
        scheme, _, given = header.partition(" ")
        if scheme.lower() != "bearer" or not self.store.matches(given.strip()):
            self.guard.failed()
            raise ApiError(401, "invalid_api_key", msg("localapi.invalid_key"),
                           headers={"WWW-Authenticate": 'Bearer realm="cloudfree-studio"'})
        wait = self.guard.take()
        if wait is not None:
            raise ApiError(429, "rate_limited", msg("localapi.rate_limited"),
                           headers={"Retry-After": str(int(wait + 0.999))})
        self.requests += 1
        self.last_at = _now_iso()

    def check_update(self) -> None:
        """No new run between `setup --update` and the restart (update_check.UpdateManager.locked)."""
        updates = getattr(self.studio, "updates", None)
        if updates is not None and updates.locked:
            raise ApiError(503, "update_pending", msg("update.locked"), headers={"Retry-After": "60"})

    def check_model(self, messages: list[dict[str, str]], max_tokens: int, borrowed: bool = False) -> None:
        """`borrowed`: another model than the chosen one answers. The assistant asks the load gate for it."""
        self.check_update()
        studio = self.studio
        models = getattr(studio, "models", None)
        try:
            if models is not None and models.needs_setup():
                raise ApiError(503, "no_model", msg("localapi.no_model"))
        except ApiError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("Model state not readable")
        if not studio.llm.loaded and not borrowed:
            blocked = studio._load_gate()
            if blocked:
                raise ApiError(503, "model_blocked", msg("localapi.model_blocked", reason=blocked))
        limit = studio.llm.context_limit
        need = estimate_tokens(sum(len(m["content"]) for m in messages)) + 16 * len(messages) + max_tokens
        if need > limit:
            raise ApiError(400, "context_length_exceeded", msg("localapi.context_too_long", limit=limit),
                           param="messages")

    def slot(self) -> None:
        if self.active >= MAX_RUNNING + MAX_WAITING:
            raise ApiError(429, "rate_limited", msg("localapi.busy"), headers={"Retry-After": "5"})

    def set_enabled(self, enabled: bool) -> None:
        self.store.set_enabled(enabled)
        if not enabled:
            stopped = self.studio.assistant.stop_api_runs()
            if stopped:
                log.info("Local API switched off: %d running answers stopped", stopped)
        self.studio.publish_status()


# ---- event pump -----------------------------------------------------------------------------
async def _pump(run: Any, queue: asyncio.Queue) -> None:
    try:
        async for _seq, event, data in run.follow(0):
            await queue.put((event, data))
    finally:
        await queue.put(None)


def _usage(stats: dict[str, Any]) -> dict[str, int]:
    prompt = int(stats.get("prompt_tokens") or 0)
    completion = int(stats.get("tokens") or 0)
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}


def _finish_reason(stats: dict[str, Any]) -> str:
    return "length" if stats.get("finish_reason") == "length" else "stop"


def _run_error(data: dict[str, Any]) -> ApiError:
    detail = str(data.get("detail") or "")
    if data.get("code") == "load_blocked":
        return ApiError(503, "model_blocked", msg("localapi.model_blocked", reason=detail))
    return ApiError(500, "internal", msg("localapi.failed", detail=detail))


# ---- routes ---------------------------------------------------------------------------------
class LocalApiPatchIn(BaseModel):
    enabled: StrictBool


def register(app: FastAPI, studio: Any) -> LocalApi:
    settings = studio.settings
    api = LocalApi(studio, LocalApiStore(settings.data_path("local_api")))
    studio.local_api = api

    def logged(request: Request, status: int, started: float) -> None:
        log.info("Local API %s %s -> %d (%.2f s)", request.method, request.url.path, status, time.monotonic() - started)

    # -- settings (normal /api rules: same origin only) --
    @app.get("/api/local-api")
    async def local_api_view():
        return api.view()

    @app.patch("/api/local-api")
    async def local_api_patch(body: LocalApiPatchIn):
        await asyncio.to_thread(api.set_enabled, body.enabled)
        return api.view()

    @app.get("/api/local-api/token")
    async def local_api_token():
        if api.store.token is None:
            raise HTTPException(404, msg("localapi.no_token"))
        return JSONResponse({"token": api.store.token}, headers={"Cache-Control": "no-store"})

    @app.post("/api/local-api/token")
    async def local_api_regenerate():
        token = await asyncio.to_thread(api.store.regenerate)
        log.info("Local API token regenerated")
        studio.publish_status()
        return JSONResponse({"token": token}, headers={"Cache-Control": "no-store"})

    # -- /v1 --
    @app.get("/v1/models")
    async def v1_models(request: Request):
        started = time.monotonic()
        try:
            api.authorize(request)
        except ApiError as exc:
            logged(request, exc.status, started)
            return exc.response()
        created = 0
        data = [{"id": api.model_name(), "object": "model", "created": created, "owned_by": "cloudfree-studio"}]
        if api.embeddings_available():
            data.append({"id": studio.wissen.embed_model_name, "object": "model", "created": created,
                         "owned_by": "cloudfree-studio"})
        logged(request, 200, started)
        return JSONResponse({"object": "list", "data": data}, headers={"Cache-Control": "no-store"})

    @app.post("/v1/chat/completions")
    async def v1_chat(request: Request):
        started = time.monotonic()
        try:
            api.authorize(request)
            req = parse_completion(await read_body(request))
            api.check_model(req["messages"], req["max_tokens"])
            api.slot()
        except ApiError as exc:
            logged(request, exc.status, started)
            return exc.response()
        api.active += 1
        released = False

        def release() -> None:
            # idempotent: from the response and from the end of the run (a stream that never
            # started still frees its slot when the answer ends)
            nonlocal released
            if not released:
                released = True
                api.active -= 1
                studio.publish_status()

        studio.publish_status()

        def start(messages: list[dict[str, str]]) -> tuple[Any, asyncio.Queue, asyncio.Task]:
            run = studio.assistant.start_api(messages, req["thinking"], req["max_tokens"], req["profile"])
            queue: asyncio.Queue = asyncio.Queue()
            return run, queue, asyncio.create_task(_pump(run, queue))

        try:
            run, queue, pump = start(req["messages"])
        except BaseException:
            release()
            raise
        if req["stream"] and run.task is not None:
            run.task.add_done_callback(lambda _t: release())
        model = api.model_name()
        completion_id = "chatcmpl-" + secrets.token_hex(12)
        created = int(time.time())

        if req["stream"]:
            logged(request, 200, started)
            return StreamingResponse(
                _stream(run, queue, pump, release, completion_id, created, model, req["include_usage"]),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        try:
            result = await _collect(request, run, queue, pump)
            if result is not None and req["format"] != "text":
                result = await _structured(api, request, req, result, start)
        except ApiError as exc:
            logged(request, exc.status, started)
            return exc.response()
        finally:
            release()
        if result is None:  # client gone
            logged(request, 499, started)
            return JSONResponse({}, status_code=499)
        answer, thought, stats = result
        message: dict[str, Any] = {"role": "assistant", "content": answer}
        if thought:
            message["reasoning_content"] = thought
        logged(request, 200, started)
        return JSONResponse({
            "id": completion_id,
            "object": "chat.completion",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": _finish_reason(stats)}],
            "usage": _usage(stats),
        }, headers={"Cache-Control": "no-store"})

    @app.post("/v1/embeddings")
    async def v1_embeddings(request: Request):
        started = time.monotonic()
        try:
            api.authorize(request)
            api.check_update()
            if not api.embeddings_available():
                raise ApiError(404, "model_not_found", msg("localapi.no_embeddings"), param="model")
            body = await read_body(request)
            if not isinstance(body, dict):
                raise _invalid(msg("localapi.field.json"))
            texts = body.get("input")
            if isinstance(texts, str):
                texts = [texts]
            if (not isinstance(texts, list) or not texts or len(texts) > MAX_EMBED_INPUTS
                    or not all(isinstance(t, str) and t.strip() and len(t) <= MAX_EMBED_CHARS for t in texts)):
                raise _invalid(msg("localapi.field.input", n=MAX_EMBED_INPUTS), "input")
            api.slot()
            api.active += 1
            try:
                vectors = await _embed(studio, texts)
            finally:
                api.active -= 1
        except ApiError as exc:
            logged(request, exc.status, started)
            return exc.response()
        tokens = sum(estimate_tokens(len(t)) for t in texts)
        logged(request, 200, started)
        return JSONResponse({
            "object": "list",
            "data": [{"object": "embedding", "index": i, "embedding": [float(x) for x in v]}
                     for i, v in enumerate(vectors)],
            "model": studio.wissen.embed_model_name,
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
        }, headers={"Cache-Control": "no-store"})

    @app.api_route("/v1/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"],
                   include_in_schema=False)
    async def v1_unknown(request: Request, rest: str):
        try:
            api.authorize(request)
        except ApiError as exc:
            return exc.response()
        return ApiError(404, "not_found", msg("localapi.not_found")).response()

    return api


async def _embed(studio: Any, texts: list[str]) -> list[Any]:
    from .helper import HelperError

    service = studio.einbettung
    memory = getattr(service.backend, "memory_bytes", None)
    if memory is None:
        from .knowledge import EMBED_MEMORY_BYTES

        memory = EMBED_MEMORY_BYTES
    blocked = await asyncio.to_thread(studio._small_model_gate, service, memory)
    if blocked and await studio._free_idle_work_models():
        blocked = await asyncio.to_thread(studio._small_model_gate, service, memory)
    if blocked:
        raise ApiError(503, "model_blocked", msg("localapi.model_blocked", reason=blocked))
    try:
        result = await service.call("embed", texts, False)
    except HelperError as exc:
        log.warning("Local API embedding failed: %s", type(exc).__name__)
        raise ApiError(500, "internal", msg("localapi.failed", detail=str(exc))) from exc
    studio.idle_gate.touch()
    return [list(row) for row in result]


async def _collect(request: Request, run: Any, queue: asyncio.Queue, pump: asyncio.Task, strip: bool = True):
    """Wait for the whole answer. None if the client went away (the run is stopped).

    `strip=False`: the text goes on after an earlier part, so the spaces between them count.
    """
    answer: list[str] = []
    thought: list[str] = []
    stats: dict[str, Any] = {}
    checked = 0.0
    try:
        while True:
            # By the clock, not only in a pause: a model that writes steadily leaves none
            if time.monotonic() - checked >= DISCONNECT_POLL_SECONDS:
                checked = time.monotonic()
                if await request.is_disconnected():
                    run.request_stop()
                    return None
            try:
                item = await asyncio.wait_for(queue.get(), DISCONNECT_POLL_SECONDS)
            except asyncio.TimeoutError:
                continue
            if item is None:
                break
            event, data = item
            if event == "token":
                answer.append(str(data.get("text") or ""))
            elif event == "thinking":
                thought.append(str(data.get("text") or ""))
            elif event == "done":
                stats = data.get("stats") or {}
            elif event == "error":
                raise _run_error(data)
    finally:
        if not run.finished:
            run.request_stop()
        pump.cancel()
    text = "".join(answer)
    return text.strip() if strip else text, "".join(thought).strip(), stats


async def _structured(api: LocalApi, request: Request, req: dict[str, Any], result: tuple[str, str, dict[str, Any]],
                      start: Callable[[list[dict[str, str]]], tuple[Any, asyncio.Queue, asyncio.Task]]):
    """The answer as checked JSON; a wrong one goes back to the model once. None if the client went away."""
    answer, thought, stats = result
    for last in (False, True):
        try:
            return parse_json_answer(answer, req["format"], req["schema"]), thought, stats
        except ValueError as exc:
            problem = str(exc)[:300]
        if stats.get("finish_reason") == "length":
            # a second try would be cut off at the same place
            raise ApiError(422, "output_truncated", msg("localapi.cut_output", n=req["max_tokens"]), param="max_tokens")
        messages = [
            *req["messages"],
            {"role": "assistant", "content": answer},
            {"role": "user", "content": f"This is not the JSON I asked for: {problem}. Return only the corrected JSON."},
        ]
        if last or not api.store.enabled:
            break
        try:
            api.check_model(messages, req["max_tokens"])
        except ApiError:
            break  # no room for a second try
        log.info("Local API: answer is not the requested JSON, asking once more")
        run, queue, pump = start(messages)
        again = await _collect(request, run, queue, pump)
        if again is None:
            return None
        answer, thought, second = again
        stats = {**second, **{k: int(stats.get(k) or 0) + int(second.get(k) or 0) for k in ("prompt_tokens", "tokens")}}
    if req["format"] == "json_schema":
        raise ApiError(422, "invalid_model_output", msg("localapi.bad_schema_output", detail=problem))
    raise ApiError(422, "invalid_model_output", msg("localapi.bad_output"))


def _chunk(completion_id: str, created: int, model: str, delta: dict[str, Any], finish: str | None = None,
           usage: dict[str, int] | None = None) -> bytes:
    payload: dict[str, Any] = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}] if usage is None else [],
    }
    if usage is not None:
        payload["usage"] = usage
    return b"data: " + json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n\n"


async def _stream(
    run: Any,
    queue: asyncio.Queue,
    pump: asyncio.Task,
    release: Callable[[], None],
    completion_id: str,
    created: int,
    model: str,
    include_usage: bool,
) -> AsyncIterator[bytes]:
    """SSE chunks like OpenAI; ": ping" every 15 s while waiting or loading; a disconnect stops the run."""
    stats: dict[str, Any] = {}
    finished = False
    try:
        yield _chunk(completion_id, created, model, {"role": "assistant", "content": ""})
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), PING_SECONDS)
            except asyncio.TimeoutError:
                yield b": ping\n\n"
                continue
            if item is None:
                break
            event, data = item
            if event == "token" and data.get("text"):
                yield _chunk(completion_id, created, model, {"content": str(data["text"])})
            elif event == "thinking" and data.get("text"):
                yield _chunk(completion_id, created, model, {"reasoning_content": str(data["text"])})
            elif event == "done":
                stats = data.get("stats") or {}
            elif event == "error":
                err = _run_error(data)
                body = api_error_payload(err.status, err.message, err.code)
                yield b"data: " + json.dumps(body, ensure_ascii=False).encode("utf-8") + b"\n\n"
                yield b"data: [DONE]\n\n"
                finished = True
                return
        yield _chunk(completion_id, created, model, {}, _finish_reason(stats))
        if include_usage:
            yield _chunk(completion_id, created, model, {}, usage=_usage(stats))
        yield b"data: [DONE]\n\n"
        finished = True
    finally:
        if not finished or not run.finished:
            # the client went away (or the stream broke): stop the answer
            run.request_stop()
        pump.cancel()
        release()
