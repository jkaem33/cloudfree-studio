# Local API (OpenAI-compatible)

From 2.1 Studio can answer other programs on the same computer through an API in the style of OpenAI's chat completions: editors, scripts, command-line tools. It uses the chat model that is active in Studio, follows the same rules as a chat in the app (one large model at a time, waiting for image jobs, unloading when idle) and never leaves the computer.

The API is **off by default**. Turn it on in **Settings › Local API**.

## Quick start

1. Open Settings › Local API and switch it on. Studio creates a token (`cfs_…`).
2. Click **Show** and **Copy** to get the token. Treat it like a password.
3. Use the base URL shown there, normally `http://127.0.0.1:8790/v1` (8790 is Studio's default port; with `STUDIO_PORT` it changes).

```bash
export CFS_TOKEN='cfs_...'   # the token from Settings › Local API
curl -s http://127.0.0.1:8790/v1/models -H "Authorization: Bearer $CFS_TOKEN"
```

## Endpoints

| Method and path | What it does |
|---|---|
| `GET /v1/models` | The chat model that is active in Studio (`owned_by: "cloudfree-studio"`) and, if one is installed, the embedding model of the knowledge feature. |
| `POST /v1/chat/completions` | A chat answer, as one JSON response or streamed as server-sent events. |
| `POST /v1/embeddings` | Vectors from the knowledge feature's embedding model, if one is installed; otherwise `404 model_not_found`. `input` is a string or a list of up to 64 strings of at most 8000 characters each. |

All requests need the header `Authorization: Bearer <token>`.

### Chat completions

Request fields Studio understands:

| Field | Meaning |
|---|---|
| `messages` | List of `{"role": "system" \| "user" \| "assistant", "content": ...}`. `content` is a string or a list of `{"type": "text", "text": "..."}` parts. Image parts are refused (`400 unsupported_content`). At most 256 messages. |
| `stream` | `true` for server-sent events, `false` (default) for one JSON response. |
| `stream_options.include_usage` | With `stream: true`, send a last chunk with token counts. |
| `max_tokens` or `max_completion_tokens` | Upper limit for the answer, capped at 8192. |
| `temperature` | Mapped to Studio's answer styles: up to 0.4 precise, from 0.9 creative, otherwise normal. |
| `reasoning` (Studio extension) or `chat_template_kwargs.enable_thinking` | `true` lets models that can think do so; the thinking arrives in `reasoning_content`. Default `false`. |
| `model` | Accepted and ignored: the answer always comes from the active chat model, and the response names it. |
| `top_p`, `stop`, `presence_penalty`, `seed` | Accepted and ignored. |
| `n` | Only `1`; more gives `400`. |

Nothing is saved: API requests do not appear as chats in Studio.

## Examples

### curl, one response

```bash
curl -s http://127.0.0.1:8790/v1/chat/completions \
  -H "Authorization: Bearer $CFS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "model": "local",
        "messages": [
          {"role": "system", "content": "Answer briefly."},
          {"role": "user", "content": "What is a haiku?"}
        ]
      }'
```

The response has the usual shape: `choices[0].message.content`, `finish_reason` (`stop` or `length`) and `usage` with `prompt_tokens`, `completion_tokens` and `total_tokens`.

### curl, streamed

```bash
curl -sN http://127.0.0.1:8790/v1/chat/completions \
  -H "Authorization: Bearer $CFS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "user", "content": "Count to five."}], "stream": true,
       "stream_options": {"include_usage": true}}'
```

Each event is a line `data: {...}` with an object `chat.completion.chunk`: first a delta with `role`, then `content` (and `reasoning_content` when thinking is on), then a chunk with `finish_reason`, the optional usage chunk and finally `data: [DONE]`. While Studio waits for an image job or loads the model, it sends a comment line `: ping` every 15 seconds so the connection stays open. Closing the connection stops the answer.

### curl, embeddings

```bash
curl -s http://127.0.0.1:8790/v1/embeddings \
  -H "Authorization: Bearer $CFS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"input": ["first text", "second text"]}'
```

### Python (`openai` package)

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8790/v1", api_key="cfs_...")

reply = client.chat.completions.create(
    model="local",
    messages=[{"role": "user", "content": "Three ideas for a rainy Sunday."}],
)
print(reply.choices[0].message.content)

stream = client.chat.completions.create(
    model="local",
    messages=[{"role": "user", "content": "Write a limerick about tea."}],
    stream=True,
)
for chunk in stream:
    if chunk.choices:  # the optional usage chunk has no choices
        print(chunk.choices[0].delta.content or "", end="", flush=True)
```

### Editors and other tools

Any tool that lets you set an "OpenAI-compatible" base URL and an API key can use Studio. The exact setting names change between versions, so check the tool's own documentation; the values are always:

- base URL `http://127.0.0.1:8790/v1`
- API key: your `cfs_…` token
- model: any name (Studio uses its active chat model)

**Continue** (VS Code, JetBrains), `config.yaml`:

```yaml
models:
  - name: Cloudfree Studio
    provider: openai
    model: local
    apiBase: http://127.0.0.1:8790/v1
    apiKey: cfs_...
    roles: [chat, edit]
```

**Zed**, `settings.json` (Zed asks for the API key in its agent settings):

```json
{
  "language_models": {
    "openai_compatible": {
      "Cloudfree Studio": {
        "api_url": "http://127.0.0.1:8790/v1",
        "available_models": [{ "name": "local", "max_tokens": 32768 }]
      }
    }
  }
}
```

**Open WebUI** and similar servers: add an OpenAI connection with the base URL and the token. They must run directly on the same computer. A program in a Docker container reaches Studio under a different host name (`host.docker.internal`), and Studio refuses such requests (see [Security](#security)).

**Web pages cannot use the API.** Studio refuses every request that comes from a browser (see below), including browser-based chat front ends that call the API from the page itself.

## Limits

| Limit | Value |
|---|---|
| Requests | 60 per minute |
| Running at the same time | 1 answer, plus up to 2 waiting; more gives `429` |
| Request size | 1 MiB |
| Answer length | 8192 tokens (`max_tokens` is capped) |
| Messages per request | 256 |
| Embedding inputs | 64 texts of at most 8000 characters |
| Wrong tokens | more than 10 per minute block the API for 60 seconds (`429`) |

The context window is the one of the active chat model in Studio; a request whose messages plus `max_tokens` do not fit gets `400 context_length_exceeded`. Answers wait while an image job runs, because only one large model fits in memory at a time; Studio's own chats and images go first.

## Security

- The API listens on the same address as Studio: only `127.0.0.1` / `::1`. Other computers on the network cannot reach it.
- Requests need the token. It is stored in Studio's data folder (`data/local-api.json`, older installs `daten/lokale-api.json`) with permissions only for your user, and never appears in exports, diagnostics or logs. **Regenerate** in Settings › Local API makes the old token invalid at once. Turning the API off makes `/v1` answer `404` as if it did not exist.
- **Browsers are blocked.** Any request with an `Origin` header, a `Sec-Fetch-Site` header other than `none`, or a `Sec-Fetch-Mode` header gets `403`, and so does every `OPTIONS` request. Studio sends no CORS headers. A web page you visit therefore cannot use the API, even if it guessed the token.
- The `Host` header must name the local address (`127.0.0.1`, `localhost` or `[::1]` with Studio's port), as for the app itself (`421` otherwise).
- The log records only method, path, status and duration, never the content of a request.
- Every program you give the token to can use your chat model as long as the API is on. Programs running as your user could also read the token file; see [SECURITY.md](../SECURITY.md) for what Studio does and does not protect against.

## Errors

Errors have the OpenAI shape `{"error": {"message": "...", "type": "...", "code": "...", "param": null}}`. The message is in the language set in Studio.

| Status | `code` | Meaning |
|---|---|---|
| 400 | `invalid_request` | The request is not valid JSON or a field is wrong. |
| 400 | `unsupported_content` | Images or other non-text content in `messages`. |
| 400 | `n_unsupported` | `n` greater than 1. |
| 400 | `context_length_exceeded` | Messages plus `max_tokens` do not fit into the model's context. |
| 401 | `invalid_api_key` | Missing or wrong token (with `WWW-Authenticate: Bearer`). |
| 403 | `browser_request` | The request came from a browser (Origin or Sec-Fetch headers, or `OPTIONS`). |
| 404 | `not_enabled` | The API is off in Settings › Local API. |
| 404 | `model_not_found` | `/v1/embeddings` without an embedding model. |
| 404 | `not_found` | An unknown path under `/v1`. |
| 413 | `too_large` | The request is larger than 1 MiB. |
| 429 | `rate_limited` | Too many requests, too many waiting, or too many wrong tokens. See `Retry-After`. |
| 503 | `no_model` | No chat model is installed yet. |
| 503 | `model_blocked` | The chat model cannot be loaded now (for example not enough free memory). |
| 500 | `internal` | Something else went wrong; the Studio log has details. |
