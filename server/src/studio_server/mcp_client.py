"""A small client for the Model Context Protocol (MCP): JSON-RPC with one program that offers tools.

Two ways to reach it: a program Studio starts (`Stdio`, one JSON message per line on its standard input and
output), or a server that runs on this computer already (`Http`, streamable HTTP, only 127.0.0.1, ::1 and
localhost). Only tools are used. What a server asks of Studio (sampling, roots, elicitation) is refused, so a
program can never reach the model or the files of the person through this connection.

Who may start and call what is decided in connections.py. Nothing here writes arguments, results or environment
values to the log.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
from collections import deque
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

from . import i18n, listener, platform_support
from .i18n import msg

log = logging.getLogger("studio.connections")

PROTOCOL = "2025-06-18"
# `npx` and `uvx` download the program when it starts for the first time
START_SECONDS = 120.0
LIST_SECONDS = 30.0
BUSY_SECONDS = 60.0  # until a server of this account takes a new connection
STOP_SECONDS = 3.0
MESSAGE_MAX = 8 * 1024 * 1024
PAGES_MAX = 20
OUTPUT_LINES = 40
OUTPUT_CHARS = 400
# What a program needs to run at all. The rest of Studio's environment is none of its business
ENV_KEPT = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TERM",
            "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "DISPLAY", "WAYLAND_DISPLAY",
            "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA",
            "USERPROFILE", "USERNAME", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES", "PROGRAMDATA", "PROCESSOR_ARCHITECTURE")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_HALF = re.compile(r"\\u[dD][89a-fA-F]")
_LINE_END = re.compile(rb"\r\n|\n|\r(?!\Z)")
_KEY_IN_PATH = re.compile(r"/(?:[^/]{16,}|(?=[^/]*\d)[^/]{8,})")

i18n.register({
    "mcp.not_found": {
        "en": "Studio did not find the program “{command}”. Give the full path, or install it first.",
        "de": "Studio findet das Programm „{command}“ nicht. Gib den vollen Pfad an oder installier es zuerst.",
    },
    "mcp.no_start": {"en": "The program did not start: {error}", "de": "Das Programm ist nicht gestartet: {error}"},
    "mcp.ended": {
        "en": "The program ended by itself (code {code}). Its last lines may say why.",
        "de": "Das Programm hat sich beendet (Code {code}). Warum, steht vielleicht in seinen letzten Zeilen.",
    },
    "mcp.timeout": {"en": "No answer within {n} seconds.", "de": "Keine Antwort innerhalb von {n} Sekunden."},
    "mcp.too_large": {
        "en": "The answer is larger than {n} MB. Studio closed the connection.",
        "de": "Die Antwort ist größer als {n} MB. Studio hat die Verbindung geschlossen.",
    },
    "mcp.unreachable": {
        "en": "Nothing answers at {url}. Is the program running?",
        "de": "Unter {url} antwortet nichts. Läuft das Programm?",
    },
    "mcp.other_account": {
        "en": "At {url} a program of another account of this computer answers. Studio sent it nothing. Start the server in your account.",
        "de": "Unter {url} antwortet ein Programm eines anderen Kontos dieses Computers. Studio hat ihm nichts geschickt. Starte den Server in deinem Konto.",
    },
    "mcp.unknown_account": {
        "en": "Studio cannot see which account of this computer the program at {url} belongs to, so it sent nothing. Try again. If that does not help, start the server in your account itself, not in a container.",
        "de": "Studio sieht nicht, zu welchem Konto dieses Computers das Programm unter {url} gehört, und hat deshalb nichts geschickt. Versuch es noch einmal. Hilft das nicht, starte den Server direkt in deinem Konto und nicht in einem Container.",
    },
    "mcp.http": {"en": "The server answered with an error (HTTP {code}).", "de": "Der Server hat mit einem Fehler geantwortet (HTTP {code})."},
    "mcp.no_mcp": {
        "en": "What answers there does not speak MCP.",
        "de": "Was dort antwortet, spricht kein MCP.",
    },
    "mcp.refused": {"en": "The program refused: {error}", "de": "Das Programm hat abgelehnt: {error}"},
    "mcp.stopped": {"en": "The connection was closed.", "de": "Die Verbindung wurde geschlossen."},
})


class McpError(Exception):
    """Something went wrong with a connection; the text is for the person."""


def loopback(url: str) -> bool:
    """Only an address on this computer: the name must be it, not something that leads there."""
    try:
        parts = urlsplit(url)
        host, _port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or parts.username is not None or parts.password is not None:
        return False
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _addresses(host: str, port: int) -> list[str]:
    found = (str(info[4][0]) for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
    return [one for one in dict.fromkeys(found) if ipaddress.ip_address(one).is_loopback]


def _messages(raw: bytes) -> list[dict[str, Any]]:
    """The messages in what was received; ValueError or RecursionError if it is no JSON. Half of a character, which JSON
    can hold (\\ud83d alone), is replaced here once: nothing later could save it, send it or count it."""
    text = raw.decode("utf-8-sig", "replace")
    found = json.loads(text)
    if _HALF.search(text):
        found = json.loads(json.dumps(found, ensure_ascii=False).encode("utf-16", "surrogatepass").decode("utf-16", "replace"))
    return [one for one in (found if isinstance(found, list) else [found]) if isinstance(one, dict)]


def search_path() -> str:
    """PATH, and where programs usually are: an app started from the Dock knows only the system's folders."""
    home = Path.home()
    more = [] if platform_support.IS_WINDOWS else [
        "/opt/homebrew/bin", "/usr/local/bin", str(home / ".local/bin"), str(home / ".bun/bin"), str(home / ".cargo/bin"),
        "/usr/bin", "/bin"]
    known = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    return os.pathsep.join(dict.fromkeys([*known, *more]))


def environment(own: dict[str, str]) -> dict[str, str]:
    kept = {k: v for k, v in os.environ.items() if k.upper() in ENV_KEPT}
    path = next((k for k in kept if k.upper() == "PATH"), "PATH")
    return {**kept, path: search_path(), **own}


class Stdio:
    """A program started for this connection. It ends with it, with everything it started."""

    def __init__(self, command: str, args: list[str], env: dict[str, str]) -> None:
        self.command, self.args, self.env = command, args, env
        self.proc: asyncio.subprocess.Process | None = None
        # The last lines of its error output, for the person (never for the log: they may hold secrets)
        self.output: deque[str] = deque(maxlen=OUTPUT_LINES)
        self._tasks: list[asyncio.Task[None]] = []

    async def open(self, session: "Session") -> None:
        env = environment(self.env)
        path = next((v for k, v in env.items() if k.upper() == "PATH"), None)
        found = shutil.which(os.path.expanduser(self.command), path=path)
        if found is None:
            raise McpError(msg("mcp.not_found", command=self.command[:200]))
        try:
            self.proc = await asyncio.create_subprocess_exec(
                found, *self.args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                env=env, cwd=Path.home(), limit=MESSAGE_MAX, **platform_support.popen_group_kwargs())
        except (OSError, ValueError) as exc:
            raise McpError(msg("mcp.no_start", error=str(exc)[:300])) from exc
        platform_support.kill_with_parent(self.proc)
        self._tasks = [asyncio.create_task(self._read(session)), asyncio.create_task(self._listen())]

    async def _read(self, session: "Session") -> None:
        assert self.proc is not None and self.proc.stdout is not None
        problem: str | None = None
        try:
            while line := await self.proc.stdout.readline():
                try:
                    messages = _messages(line)
                except (ValueError, RecursionError):
                    continue  # a greeting or a warning on the wrong output: other clients skip it as well
                for one in messages:
                    await session.received(one)
        except ValueError:  # longer than `limit`
            problem = msg("mcp.too_large", n=MESSAGE_MAX // 1024 // 1024)
        except OSError:
            pass
        if problem is None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self.proc.wait()), 1)
            await asyncio.sleep(.05)  # its last words
            problem = msg("mcp.ended", code=self.proc.returncode if self.proc.returncode is not None else "?")
        session.broke(problem)

    async def _listen(self) -> None:
        assert self.proc is not None and self.proc.stderr is not None
        rest = b""
        with contextlib.suppress(OSError):
            while chunk := await self.proc.stderr.read(4096):
                *lines, rest = (rest + chunk).replace(b"\r", b"\n").split(b"\n")
                rest = rest[-OUTPUT_CHARS * 4:]
                self.output.extend(filter(None, map(self._line, lines)))
        if text := self._line(rest):
            self.output.append(text)

    @staticmethod
    def _line(raw: bytes) -> str:
        return _ANSI.sub("", raw.decode("utf-8", "replace")).strip()[:OUTPUT_CHARS]

    async def send(self, message: dict[str, Any], session: "Session") -> None:
        if self.proc is None or self.proc.stdin is None or self.proc.returncode is not None:
            raise McpError(session.problem or msg("mcp.stopped"))
        try:
            self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
            await self.proc.stdin.drain()
        except (OSError, RuntimeError) as exc:
            raise McpError(session.problem or msg("mcp.stopped")) from exc

    async def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            if not platform_support.IS_WINDOWS:
                # The polite way of the protocol: a closed input. Windows finds what the program started only while it runs
                with contextlib.suppress(OSError, RuntimeError):
                    assert proc.stdin is not None
                    proc.stdin.close()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(proc.wait()), .5)
            await platform_support.terminate_tree_async(proc, STOP_SECONDS)
            platform_support.end_group(proc.pid)
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


class Http:
    """A server that runs already. Each request is a POST; the answer is JSON or a short event stream.

    Another account of this computer can listen where the server is not running, or on the other address of `localhost`.
    So Studio settles on one address and looks at each new connection, before it sends anything, who holds the other end.
    Only a program of this account gets something. Where this computer cannot say it at all, so does one without a key.
    """

    output: deque[str] = deque(maxlen=0)

    def __init__(self, url: str, headers: dict[str, str]) -> None:
        self.url, self.headers = url, headers
        self.client: httpx.AsyncClient | None = None
        self.session_id: str | None = None
        self.target = httpx.URL()  # `url` with the numeric address, once `open` has settled on one
        self.shown = ""  # for messages, without what may be a key
        self.holds_key = True

    async def open(self, session: "Session") -> None:
        if not loopback(self.url):
            raise McpError(msg("connections.url"))
        parts = urlsplit(self.url)
        self.shown = f"{parts.scheme}://{parts.netloc}"
        self.holds_key = bool(self.headers or parts.query or _KEY_IN_PATH.search(parts.path))
        # No proxy from the environment and no redirect: nothing may lead away from this computer
        self.client = httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(None, connect=5))
        self.target = await self._one_address()

    async def _one_address(self) -> httpx.URL:
        """`localhost` can be 127.0.0.1 and ::1: the address where a program of this account listens."""
        url = httpx.URL(self.url)
        if url.host != "localhost":
            return url
        port = self._port(url)
        with contextlib.suppress(OSError):
            found = {}
            for address in await asyncio.to_thread(_addresses, url.host, port):
                with contextlib.suppress(OSError, TimeoutError):
                    _, writer = await asyncio.wait_for(asyncio.open_connection(address, port), 5)
                    try:
                        whose = await self._whose(writer.get_extra_info)
                    finally:
                        writer.close()
                    if whose == listener.OWN:
                        return url.copy_with(host=address)
                    found.setdefault(whose, address)
            for whose in (listener.UNKNOWN, listener.UNCLEAR, listener.OTHER):
                if whose in found:
                    return url.copy_with(host=found[whose])
        raise McpError(msg("mcp.unreachable", url=self.shown))

    @staticmethod
    def _port(url: httpx.URL) -> int:
        return url.port or (443 if url.scheme == "https" else 80)

    @staticmethod
    async def _whose(about: Callable[[str], Any], here: str = "sockname", there: str = "peername") -> str:
        """The account at the other end of this very connection. Who listens on the port may be somebody else by now."""
        with contextlib.suppress(OSError):  # it has ended already
            ends = about(here), about(there)
            if all(ends):
                return await asyncio.to_thread(listener.far_end, *ends, BUSY_SECONDS)
        return listener.UNCLEAR

    async def _look(self, event: str, info: dict[str, Any]) -> None:
        """Called by the HTTP library. The connection stands, and nothing went through it yet."""
        if event != "connection.connect_tcp.complete":
            return
        whose = await self._whose(info["return_value"].get_extra_info, "client_addr", "server_addr")
        if whose == listener.OWN or whose == listener.UNKNOWN and not self.holds_key:
            return
        await info["return_value"].aclose()
        raise McpError(msg("mcp.other_account" if whose == listener.OTHER else "mcp.unknown_account", url=self.shown))

    def _request(self, headers: dict[str, str]) -> dict[str, Any]:
        """The server still reads the name the person gave, also in its certificate."""
        url = httpx.URL(self.url)
        return {"url": self.target, "headers": {**headers, "Host": url.netloc.decode("ascii")},
                "extensions": {"trace": self._look, "sni_hostname": url.host}}

    async def send(self, message: dict[str, Any], session: "Session") -> None:
        if self.client is None:
            raise McpError(msg("mcp.stopped"))
        headers = {**self.headers, "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if session.protocol:
            headers["MCP-Protocol-Version"] = session.protocol
        try:
            async with self.client.stream("POST", **self._request(headers), content=json.dumps(message, ensure_ascii=False).encode()) as res:
                if res.status_code == 404 and self.session_id:
                    session.broke(msg("mcp.stopped"))
                if res.status_code >= 300:
                    raise McpError(msg("mcp.http", code=res.status_code))
                self.session_id = res.headers.get("mcp-session-id") or self.session_id
                if "id" not in message or res.status_code == 202:
                    return
                if res.headers.get("content-type", "").startswith("text/event-stream"):
                    await self._events(res, session)
                else:
                    await self._take(await self._body(res), session)
        except httpx.HTTPError as exc:
            raise McpError(msg("mcp.unreachable", url=self.shown)) from exc

    @staticmethod
    async def _body(res: httpx.Response) -> bytes:
        body = bytearray()
        async for chunk in res.aiter_bytes():
            body += chunk
            if len(body) > MESSAGE_MAX:
                raise McpError(msg("mcp.too_large", n=MESSAGE_MAX // 1024 // 1024))
        return bytes(body)

    @classmethod
    async def _events(cls, res: httpx.Response, session: "Session") -> None:
        data: list[bytes] = []
        size, rest = 0, bytearray()  # not `aiter_lines`: that keeps a line without an end, however long it gets
        async for chunk in res.aiter_bytes():
            size += len(chunk)
            if size > MESSAGE_MAX:
                raise McpError(msg("mcp.too_large", n=MESSAGE_MAX // 1024 // 1024))
            known = max(0, len(rest) - 1)
            rest += chunk
            if _LINE_END.search(rest, known) is None:
                continue
            *lines, last = _LINE_END.split(bytes(rest))
            rest = bytearray(last)
            for line in lines:
                if line.startswith(b"data:"):
                    data.append(line[5:].removeprefix(b" "))
                elif not line and data:
                    await cls._take(b"\n".join(data), session)
                    data = []
        if rest.startswith(b"data:"):
            data.append(bytes(rest[5:]))
        if data:
            await cls._take(b"\n".join(data), session)

    @staticmethod
    async def _take(raw: bytes, session: "Session") -> None:
        try:
            messages = _messages(raw)
        except (ValueError, RecursionError) as exc:
            raise McpError(msg("mcp.no_mcp")) from exc
        for one in messages:
            await session.received(one)

    async def close(self) -> None:
        client, self.client = self.client, None
        if client is None:
            return
        if self.session_id:
            with contextlib.suppress(httpx.HTTPError, McpError):
                await client.delete(**self._request({**self.headers, "Mcp-Session-Id": self.session_id}), timeout=2)
        await client.aclose()


class Session:
    """One open connection: `open`, then `tools` and `call`."""

    def __init__(self, transport: Stdio | Http, version: str) -> None:
        self.transport = transport
        self.version = version
        self.protocol = ""
        self.server: dict[str, Any] = {}
        self.problem: str | None = None  # why it broke
        self.tools_changed = False
        self._next = 0
        self._waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}

    @property
    def alive(self) -> bool:
        return self.problem is None

    def broke(self, problem: str) -> None:
        self.problem = self.problem or problem
        for future in self._waiting.values():
            if not future.done():
                future.set_exception(McpError(self.problem))

    async def received(self, message: dict[str, Any]) -> None:
        number, method = message.get("id"), message.get("method")
        if method is None:
            future = self._waiting.get(number) if isinstance(number, int) else None
            if future is not None and not future.done():
                future.set_result(message)
        elif number is not None:
            # Studio offers nothing back: no model, no folders, no questions to the person
            answer: dict[str, Any] = {"jsonrpc": "2.0", "id": number}
            answer |= {"result": {}} if method == "ping" else {"error": {"code": -32601, "message": "Not supported"}}
            with contextlib.suppress(McpError):
                await self.transport.send(answer, self)
        elif method == "notifications/tools/list_changed":
            self.tools_changed = True

    async def request(self, method: str, params: dict[str, Any], seconds: float) -> dict[str, Any]:
        if self.problem is not None:
            raise McpError(self.problem)
        self._next += 1
        number = self._next
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._waiting[number] = future

        async def exchange() -> dict[str, Any]:
            sending = asyncio.create_task(self.transport.send({"jsonrpc": "2.0", "id": number, "method": method, "params": params}, self))
            try:
                # Over HTTP, sending lasts as long as the answer
                await asyncio.wait({sending, future}, return_when=asyncio.FIRST_COMPLETED)
                if not future.done():
                    await sending
                    if isinstance(self.transport, Http):
                        raise McpError(msg("mcp.no_mcp"))
                return await future
            finally:
                sending.cancel()
                with contextlib.suppress(asyncio.CancelledError, McpError):
                    await sending

        try:
            answer = await asyncio.wait_for(exchange(), seconds)
        except (TimeoutError, asyncio.CancelledError) as exc:
            if method != "initialize" and self.problem is None:
                with contextlib.suppress(McpError, TimeoutError):
                    await asyncio.wait_for(self.notify("notifications/cancelled", {"requestId": number}), 1)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise McpError(msg("mcp.timeout", n=round(seconds))) from exc
        finally:
            del self._waiting[number]
            if future.done() and not future.cancelled():
                future.exception()  # seen: no warning about an exception nobody fetched
        if isinstance(error := answer.get("error"), dict):
            raise McpError(msg("mcp.refused", error=str(error.get("message") or error.get("code") or "?")[:500]))
        result = answer.get("result")
        if not isinstance(result, dict):
            raise McpError(msg("mcp.no_mcp"))
        return result

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        await self.transport.send({"jsonrpc": "2.0", "method": method, **({"params": params} if params else {})}, self)

    async def open(self) -> list[dict[str, Any]]:
        """Start and introduce each other. Returns the tools."""
        try:
            await self.transport.open(self)
            hello = await self.request("initialize", {
                "protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "cloudfree-studio", "version": self.version},
            }, START_SECONDS)
            self.protocol = str(hello.get("protocolVersion") or PROTOCOL)[:40]
            info = hello.get("serverInfo")
            self.server = info if isinstance(info, dict) else {}
            await self.notify("notifications/initialized")
            return await self.tools()
        except BaseException:
            await self.close()
            raise

    async def tools(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        cursor: Any = None
        self.tools_changed = False
        for _ in range(PAGES_MAX):
            page = await self.request("tools/list", {"cursor": cursor} if cursor else {}, LIST_SECONDS)
            rows = page.get("tools")
            found.extend(t for t in (rows if isinstance(rows, list) else []) if isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return found

    async def call(self, name: str, arguments: dict[str, Any], seconds: float) -> dict[str, Any]:
        return await self.request("tools/call", {"name": name, "arguments": arguments}, seconds)

    async def close(self) -> None:
        self.problem = self.problem or msg("mcp.stopped")
        self.broke(self.problem)
        await self.transport.close()


def result_text(result: dict[str, Any]) -> str:
    """The answer of a tool as text. Pictures and sound are only named: the model could not see them here."""
    parts: list[str] = []
    content = result.get("content")
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        inner = block.get("resource")
        if kind == "text":
            parts.append(str(block.get("text") or ""))
        elif kind == "resource" and isinstance(inner, dict) and isinstance(inner.get("text"), str):
            parts.append(f"{inner.get('uri') or ''}\n{inner['text']}".strip())
        elif kind == "resource_link":
            parts.append(" ".join(str(block[k]) for k in ("title", "name", "uri", "description") if block.get(k)))
        elif kind:
            mime = block.get("mimeType") or (inner.get("mimeType") if isinstance(inner, dict) else None)
            parts.append(f"[{kind}{f', {mime}' if mime else ''}: not shown]")
    text = "\n\n".join(p for p in parts if p.strip())
    if not text and result.get("structuredContent") is not None:
        text = json.dumps(result["structuredContent"], ensure_ascii=False)
    return text
