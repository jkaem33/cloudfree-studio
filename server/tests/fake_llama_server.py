"""Fake `llama-server` for tests: the parts of the HTTP API Studio uses, no model.

Installed by the tests as an executable `llama-server` (with a `#!python` line).
Configuration comes from `fake-config.json` next to the executable, because Studio
starts llama-server with a filtered environment. Keys (all optional):

- script: list of text pieces streamed by /completion (default: thinking + answer)
- load_seconds: /health answers 503 "Loading model" this long after start
- scripts: list of such lists, one for each /completion request in turn (the last one stays)
- lost_ids: the ids of this many pieces never arrive (as with a character made of several tokens)
- turn_id: the token that ends the turn arrives too, without a text, and counts
- token_delay: seconds between streamed pieces
- prompt_seconds: /completion sends nothing at all this long (reading the prompt or a picture)
- prompt_parts: with `return_progress`, it tells instead how far it is after each of so many parts
- crash_after: exit the whole process (code 3) after this many pieces
- fail_start: print this text and exit 1 before binding
- model_path_override: /props reports this model path (a "foreign" server)
- ignore_term: ignore SIGTERM (Studio must escalate to SIGKILL)
- devices: lines that `--list-devices` prints (default: no graphics card, like a build that finds none)
- log: path of a JSON-lines file; every request and the start is appended there
- embed_dims: length of the embedding vectors (default 1024)
- embed_delay: seconds before an embedding answer
- embed_fail: answer /v1/embeddings and /embedding with HTTP 500 and this message
- embed_crash: exit the whole process (code 3) on the next embedding request
- add_bos / add_eos: /tokenize with `add_special` adds BOS / EOS (default: neither, like
  a GGUF without `add_eos_token`)

Implements: GET /health, GET /props, POST /apply-template (ChatML like Qwen, honours
`chat_template_kwargs.enable_thinking` and `tools`), POST /completion (SSE with
`stream: true`, `n_predict` limit -> stop_type "limit", context size check,
`multimodal_data` must match the media markers, `return_tokens` and prompts mixed from
text and token ids). Every route but /health needs
`Authorization: Bearer $LLAMA_API_KEY`.

With `--embedding` (embedding server, see `studio_server.embedding_llamacpp`):
POST /tokenize (`add_special`, `parse_special`; a word = a token), POST /v1/embeddings and
POST /embedding (strings or lists of token ids; a bag of the tokens, deliberately NOT
normalised; inputs longer than `-ub` (default 512) are refused like the real server).
Without `--embedding` both embedding routes answer 501 like the real server. The log
records only counts, never text.
"""

import json
import os
import re
import signal
import socketserver
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(sys.argv[0]).resolve().parent


class _Config(dict):
    """fake-config.json, read again on every access (tests change it between requests)."""

    def _load(self):
        try:
            return json.loads((HERE / "fake-config.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def get(self, key, default=None):
        return self._load().get(key, default)

    def __getitem__(self, key):
        return self._load()[key]


CONFIG = _Config()

MARKER = "<__media__>"
DEFAULT_SCRIPT = ["Let me", " think.", "</think>", "\n\nHello", " from", " llama", "!"]
STARTED = time.monotonic()
LOCK = threading.Lock()
PIECES = [0]
REQUESTS = [0]
READING = threading.Lock()


def arg(name, default=None):
    argv = sys.argv[1:]
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default


# Token ids of the fake tokenizer (the Qwen3 values, so logs look familiar)
BOS_ID = 151642
EOS_ID = 151643
SPECIAL = {"<|endoftext|>": EOS_ID, "<|im_start|>": 151644, "<|im_end|>": 151645, "<tool_call>": 151657, "</think>": 151668}
_SPECIAL_RE = re.compile("(" + "|".join(re.escape(t) for t in SPECIAL) + ")")


def embedding_mode():
    return "--embedding" in sys.argv[1:] or "--embeddings" in sys.argv[1:]


def fake_tokenize(text, add_special=False, parse_special=True):
    """A word or a punctuation mark = one token (id from a hash). Special tokens only with parse_special."""
    ids = []
    pieces = _SPECIAL_RE.split(text) if parse_special else [text]
    for piece in pieces:
        if parse_special and piece in SPECIAL:
            ids.append(SPECIAL[piece])
            continue
        for word in re.findall(r"\w+|[^\w\s]", piece):
            ids.append(1000 + zlib.crc32(word.lower().encode("utf-8")) % 100000)
    if add_special:
        if CONFIG.get("add_bos"):
            ids.insert(0, BOS_ID)
        if CONFIG.get("add_eos"):
            ids.append(EOS_ID)
    return ids


def fake_vector(tokens, dims):
    """Bag of the (non-special) tokens, scaled by 3 so that the client has to normalise."""
    v = [0.0] * dims
    for t in tokens:
        if t not in (BOS_ID, EOS_ID):
            v[t % dims] += 3.0
    if not any(v):
        v[0] = 3.0
    return v


def log(event):
    path = CONFIG.get("log")
    if not path:
        return
    with LOCK, open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # quiet
        pass

    def _json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self):
        key = os.environ.get("LLAMA_API_KEY", "")
        ok = bool(key) and self.headers.get("Authorization") == f"Bearer {key}"
        if not ok:
            self._json(401, {"error": {"code": 401, "message": "Invalid API Key", "type": "authentication_error"}})
        return ok

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if self.path == "/health":
            if time.monotonic() - STARTED < float(CONFIG.get("load_seconds") or 0):
                return self._json(503, {"error": {"code": 503, "message": "Loading model", "type": "unavailable_error"}})
            return self._json(200, {"status": "ok"})
        if not self._authorized():
            return
        if self.path == "/props":
            return self._json(200, {
                "model_path": CONFIG.get("model_path_override") or arg("-m"),
                "n_ctx": int(arg("-c", "4096")),
                "modalities": {"vision": arg("--mmproj") is not None},
                "bos_token": "<|endoftext|>",
                "eos_token": "<|endoftext|>",
            })
        if self.path == "/slots":
            with READING:  # like the real server: the answer comes between two parts of a prompt
                return self._json(200, [])
        self._json(404, {"error": {"code": 404, "message": "File Not Found", "type": "not_found_error"}})

    def do_POST(self):
        if not self._authorized():
            return
        body = self._body()
        if self.path in ("/tokenize", "/v1/embeddings", "/embedding", "/embeddings"):
            return self._embedding_routes(body)
        log({"path": self.path, "body": body})
        if self.path == "/apply-template":
            return self._apply_template(body)
        if self.path == "/completion":
            return self._completion(body)
        self._json(404, {"error": {"code": 404, "message": "File Not Found", "type": "not_found_error"}})

    def _embedding_routes(self, body):
        if self.path == "/tokenize":
            content = body.get("content")
            tokens = fake_tokenize(str(content or ""), bool(body.get("add_special", False)), bool(body.get("parse_special", True)))
            log({"path": self.path, "n_tokens": len(tokens), "add_special": bool(body.get("add_special", False)),
                 "parse_special": bool(body.get("parse_special", True))})
            return self._json(200, {"tokens": tokens})
        if not embedding_mode():
            log({"path": self.path, "refused": "no --embedding"})
            return self._json(501, {"error": {"code": 501, "type": "not_supported_error",
                                              "message": "This server does not support embeddings. Start it with `--embeddings`"}})
        oai = self.path == "/v1/embeddings"
        prompt = body.get("input") if "input" in body else body.get("content")
        if prompt is None:
            return self._json(400, {"error": {"code": 400, "type": "invalid_request_error", "message": "\"input\" or \"content\" must be provided"}})
        if isinstance(prompt, list) and prompt and all(isinstance(t, int) for t in prompt):
            prompts = [prompt]
        elif isinstance(prompt, list):
            prompts = prompt
        else:
            prompts = [prompt]
        tokenized = []
        for p in prompts:
            if isinstance(p, str):
                tokenized.append(fake_tokenize(p, True, True))
            elif isinstance(p, list) and all(isinstance(t, int) and not isinstance(t, bool) for t in p):
                tokenized.append(list(p))
            else:
                return self._json(400, {"error": {"code": 400, "type": "invalid_request_error", "message": "bad input"}})
        if not tokenized or any(not t for t in tokenized):
            return self._json(400, {"error": {"code": 400, "type": "invalid_request_error", "message": "Input content cannot be empty"}})
        log({"path": self.path, "n_inputs": len(tokenized), "n_tokens": [len(t) for t in tokenized],
             "eos_last": [t[-1] == EOS_ID for t in tokenized], "kinds": sorted({type(p).__name__ for p in prompts})})
        if CONFIG.get("embed_crash"):
            os._exit(3)
        delay = float(CONFIG.get("embed_delay") or 0)
        if delay:
            time.sleep(delay)
        if CONFIG.get("embed_fail"):
            return self._json(500, {"error": {"code": 500, "type": "server_error", "message": str(CONFIG.get("embed_fail"))}})
        ub = int(arg("-ub", "512"))
        for t in tokenized:
            if len(t) > ub:
                return self._json(500, {"error": {"code": 500, "type": "server_error", "message":
                    f"input ({len(t)} tokens) is too large to process. increase the physical batch size (current batch size: {ub})"}})
        dims = int(CONFIG.get("embed_dims") or 1024)
        vectors = [fake_vector(t, dims) for t in tokenized]
        if oai:
            return self._json(200, {
                "model": Path(arg("-m", "model.gguf")).name, "object": "list",
                "usage": {"prompt_tokens": sum(len(t) for t in tokenized), "total_tokens": sum(len(t) for t in tokenized)},
                "data": [{"embedding": v, "index": i, "object": "embedding"} for i, v in enumerate(vectors)],
            })
        return self._json(200, [{"index": i, "embedding": [v]} for i, v in enumerate(vectors)])

    def _apply_template(self, body):
        kwargs = body.get("chat_template_kwargs") or {}
        thinking = kwargs.get("enable_thinking", True)
        parts = []
        if body.get("tools"):
            parts.append("<|im_start|>system\n# Tools\n" + json.dumps(body["tools"]) + "<|im_end|>\n")
        for m in body.get("messages") or []:
            for call in m.get("tool_calls") or []:
                if not isinstance((call.get("function") or {}).get("arguments"), str):
                    return self._json(500, {"error": {"code": 500, "message": "type must be string", "type": "server_error"}})
            content = m.get("content")
            if not isinstance(content, str):
                return self._json(400, {"error": {"code": 400, "message": "content must be a string", "type": "invalid_request_error"}})
            parts.append(f"<|im_start|>{m['role']}\n{content}<|im_end|>\n")
        parts.append("<|im_start|>assistant\n" + ("<think>\n" if thinking else "<think>\n\n</think>\n\n"))
        self._json(200, {"prompt": "".join(parts)})

    def _completion(self, body):
        prompt = body.get("prompt")
        images = []
        if isinstance(prompt, dict):
            images = prompt.get("multimodal_data") or []
            prompt = prompt.get("prompt_string") or ""
        if isinstance(prompt, list):
            if not any(isinstance(p, int) for p in prompt):
                # the real server takes such a list for separate prompts, which Studio never wants
                return self._json(400, {"error": {"code": 400, "message": "separate prompts", "type": "invalid_request_error"}})
            prompt = "".join(p if isinstance(p, str) else "####" for p in prompt)
        if prompt.count(MARKER) != len(images):
            return self._json(400, {"error": {"code": 400, "message": "number of bitmaps does not match markers", "type": "invalid_request_error"}})
        if images and arg("--mmproj") is None:
            return self._json(500, {"error": {"code": 500, "message": "image input is not supported", "type": "server_error"}})
        n_prompt = max(1, len(prompt) // 4)
        n_ctx = int(arg("-c", "4096"))
        if n_prompt > n_ctx:
            return self._json(400, {"error": {"code": 400, "message": "the request exceeds the available context size",
                                              "type": "exceed_context_size_error", "n_prompt_tokens": n_prompt, "n_ctx": n_ctx}})
        script = list(CONFIG.get("script") or DEFAULT_SCRIPT)
        if CONFIG.get("scripts"):
            script = list(CONFIG["scripts"][min(REQUESTS[0], len(CONFIG["scripts"]) - 1)])
        REQUESTS[0] += 1
        limit = int(body.get("n_predict") or -1)
        stop_type = "eos"
        if 0 <= limit < len(script):
            script = script[:limit]
            stop_type = "limit"
        reading = float(CONFIG.get("prompt_seconds") or 0)
        parts = int(CONFIG.get("prompt_parts") or 0) if body.get("return_progress") else 0
        if not parts:
            with READING:
                time.sleep(reading)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        delay = float(CONFIG.get("token_delay") or 0)
        crash_after = CONFIG.get("crash_after")
        try:
            for part in range(parts):
                told = {"content": "", "stop": False, "tokens": [], "prompt_progress": {
                    "total": n_prompt, "cache": 0, "processed": n_prompt * part // parts, "time_ms": int(reading * 1000 * part / parts)}}
                self.wfile.write(f"data: {json.dumps(told)}\n\n".encode())
                self.wfile.flush()
                time.sleep(reading / parts)
            for i, text in enumerate(script, 1):
                if delay:
                    time.sleep(delay)
                with LOCK:
                    PIECES[0] += 1
                    count = PIECES[0]
                if crash_after is not None and count > int(crash_after):
                    os._exit(3)
                event = {"content": text, "stop": False, "tokens_predicted": i, "tokens_evaluated": n_prompt}
                if i > int(CONFIG.get("lost_ids") or 0):
                    event["tokens"] = [SPECIAL.get(text, 100 + i)]  # the real server sends them in a stream in any case
                # like the real server: characters outside ASCII are not escaped
                self.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode())
                self.wfile.flush()
            total = len(script)
            if CONFIG.get("turn_id") and stop_type == "eos":
                total += 1
                event = {"content": "", "stop": False, "tokens_predicted": total, "tokens_evaluated": n_prompt, "tokens": [SPECIAL["<|im_end|>"]]}
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
            final = {
                "content": "", "stop": True, "stop_type": stop_type, "tokens_predicted": total,
                "tokens_evaluated": n_prompt,
                "timings": {"predicted_per_second": 42.5, "prompt_n": n_prompt, "predicted_n": total, "cache_n": 0},
            }
            self.wfile.write(f"data: {json.dumps(final)}\n\n".encode())
            self.wfile.flush()
            log({"event": "completed", "pieces": len(script)})
        except (BrokenPipeError, ConnectionResetError):
            log({"event": "cancelled"})
        self.close_connection = True


class Server(ThreadingHTTPServer):
    """No reverse DNS on bind: HTTPServer.server_bind calls socket.getfqdn(), which can block for
    a long time on CI runners (macOS) and kept the fake from ever answering."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = host, port


def main():
    log({"event": "start", "argv": sys.argv[1:], "has_key": bool(os.environ.get("LLAMA_API_KEY")),
         "env_keys": sorted(os.environ)})
    if "--list-devices" in sys.argv[1:]:
        print("\n".join(["Available devices:", *(CONFIG.get("devices") or ["  (none)"])]), flush=True)
        return
    if CONFIG.get("fail_start"):
        print(CONFIG["fail_start"], flush=True)
        sys.exit(1)
    if CONFIG.get("ignore_term"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    host, port = arg("--host", "127.0.0.1"), int(arg("--port", "8080"))
    try:
        server = Server((host, port), Handler)
    except OSError as exc:
        print(f"error: couldn't bind HTTP server socket, hostname: {host}, port: {port}: {exc}", flush=True)
        sys.exit(1)
    server.daemon_threads = True
    print(f"main: server is listening on http://{host}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
