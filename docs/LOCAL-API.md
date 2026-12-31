# Local API

Other programs on the same computer, such as editors and scripts, can use the chat model of Studio through an API in the style of OpenAI's chat completions, or in the style of Anthropic's messages. Coding agents can call tools through both. The same rules apply as for a chat in the app: one large model at a time, waiting for image jobs, unloading when idle.

The API is **off by default**. You turn it on in **Settings › Local API**. In the [security modes](MODES.md) Offline and Enterprise it does not exist.

## Quick start

1. Open Settings › Local API and switch on **Allow programs on this computer**. Studio creates a key (`cfs_…`), called token below.
2. Click **Show** and **Copy** to get it. Treat it like a password.
3. Use the base URL shown there, normally `http://127.0.0.1:8790/v1` (8790 is Studio's default port; if you start Studio with `./start.sh` or `start.ps1`, `STUDIO_PORT` changes it).

```bash
export CFS_TOKEN='cfs_...'   # the token from Settings › Local API
curl -s http://127.0.0.1:8790/v1/models -H "Authorization: Bearer $CFS_TOKEN"
```

## Endpoints

| Method and path | What it does |
|---|---|
| `GET /v1/models`, `GET /v1/models/{id}` | The chat model that is active in Studio (`owned_by: "cloudfree-studio"`) and, if one is installed, the embedding model of the knowledge feature. `context_length` (also as `max_model_len`) is the size of the context, `max_output_tokens` the longest answer. |
| `POST /v1/chat/completions` | A chat answer, as one JSON response or streamed as server-sent events. |
| `POST /v1/messages` | The same in the form of the Anthropic API, see [Anthropic form](#anthropic-form). |
| `POST /v1/messages/count_tokens` | An estimate of how many tokens such a request has. |
| `POST /v1/embeddings` | Vectors from the knowledge feature's embedding model, if one is installed; otherwise `404 model_not_found`. `input` is a string or a list of up to 64 strings. The model reads at most 1000 tokens of a text (about 4000 characters of English, less in other languages); a longer one gives `400 context_length_exceeded` instead of the vector of its beginning, so split it first. |

All requests need the token, as `Authorization: Bearer <token>` or as `x-api-key: <token>`.

### Chat completions

Request fields Studio understands:

| Field | Meaning |
|---|---|
| `messages` | List of `{"role": "system" \| "user" \| "assistant" \| "tool", "content": ...}`. The role `developer` counts as `system`. `content` is a string or a list of `{"type": "text", "text": "..."}` parts. Image parts are refused (`400 unsupported_content`). System messages at the start become one; the model sees a later one as a user message. At most 2000 messages. |
| `stream` | `true` for server-sent events, `false` (default) for one JSON response. |
| `stream_options.include_usage` | With `stream: true`, send a last chunk with token counts. |
| `max_tokens` or `max_completion_tokens` | Upper limit for the answer, at most 8192. Studio reserves this room: messages, tools and `max_tokens` must fit into the model's context. Without a value, or with one above 8192, a long conversation gets the room that is left, as long as that is at least 1024 tokens. |
| `response_format` | `text` (default), `json_object` or `json_schema`, see [JSON output](#json-output). |
| `tools`, `tool_choice`, `parallel_tool_calls` | See [Tools](#tools). The old `functions` and `function_call` give `400`. |
| `temperature` | Mapped to Studio's answer styles: up to 0.4 precise, from 0.9 creative, otherwise normal. |
| `reasoning` (Studio extension) or `chat_template_kwargs.enable_thinking` | `true` lets models that can think do so; the thinking arrives in `reasoning_content`. Default `false`. |
| `model` | Accepted and ignored: the answer always comes from the active chat model, and the response names it. |
| `top_p`, `stop`, `presence_penalty`, `frequency_penalty`, `seed`, `user`, `metadata`, `store`, `service_tier`, `reasoning_effort`, `verbosity` | Accepted and ignored. |
| `logprobs`, `top_logprobs`, `logit_bias`, `audio`, `modalities` other than text | Not supported, gives `400`. |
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

Each event is a line `data: {...}` with an object `chat.completion.chunk`: first a delta with `role`, then `content` (and `reasoning_content` when thinking is on), then a chunk with `finish_reason`, the optional usage chunk and finally `data: [DONE]`. While Studio waits for an image job or loads the model, it sends a comment line `: ping` every 15 seconds so the connection stays open. Closing the connection stops the answer. If something goes wrong while the answer is written, or Studio stops it, for example because you switch the API off, the stream ends with an event `data: {"error": {...}}` before `[DONE]` and has no `finish_reason`.

### curl, embeddings

```bash
curl -s http://127.0.0.1:8790/v1/embeddings \
  -H "Authorization: Bearer $CFS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"input": ["first text", "second text"]}'
```

### In the terminal

A small command asks the running Studio and prints the answer while it is written. It finds the token and the port by itself:

```bash
./studio "What is a haiku?"                       # Mac, Linux, in the Studio folder
cat notes.txt | ./studio "Summarize this"         # text from a pipe is added to the question
git diff | ./studio --system "in one sentence" "What changed?" > message.txt
```
```powershell
.\studio.ps1 "What is a haiku?"                    # Windows
Get-Content notes.txt | .\studio.ps1 "Summarize this"
```

- Options: `--think` (the thoughts go to stderr), `--json` (one checked JSON object), `--no-stream`, `--system TEXT`, `--max-tokens N`, `--port N`, `--lang en|de`, `--help`.
- Exit codes: 0 answered, 1 an error Studio named, 2 a wrong call, 3 Studio does not run, or the program on its port belongs to another account or to one the command cannot see, 4 the local API is off, 5 the answer was cut off at the length limit, 130 stopped with Ctrl+C.
- It works only in the account Studio runs in, because the token is readable only there. It never prints the token and never switches the API on. Only a program of this account gets the token and the question. In a terminal window, control characters in an answer are left out; a pipe or a file gets the answer unchanged.
- To call it from everywhere, put a link into a folder of your `PATH`: `ln -s "$PWD/studio" ~/.local/bin/studio`.
- **Packaged apps** have no such script, but the same command inside: on a Mac `"/Applications/Cloudfree.app/Contents/Resources/Studio/runtime/bin/python3.13" -IB -m studio_server.ask "What is a haiku?"`. Settings › Local API shows the line for your computer. This path is taken from the build scripts and was not tried with a packaged app.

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

Any tool that lets you set an "OpenAI-compatible" base URL and an API key can use Studio. The names of the settings can differ, so check the tool's own documentation. The values are always:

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

**Zed**, `settings.json` (Zed asks for the API key in its agent settings). `max_tokens` is the size of the context Zed may use; keep it at least 8192 below the context of your model:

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

## Tools

A program can offer the model tools. Studio runs none of them: it hands the calls to the program, and the program sends the results back.

```bash
curl -s http://127.0.0.1:8790/v1/chat/completions \
  -H "Authorization: Bearer $CFS_TOKEN" -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "user", "content": "What is in notes.txt?"}],
       "tools": [{"type": "function", "function": {"name": "read_file", "description": "Read a file",
         "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}]}'
```

- The answer has `finish_reason: "tool_calls"` and `message.tool_calls`, each with an `id`, a name and `arguments` as JSON text. One answer can hold several calls; `parallel_tool_calls: false` keeps only the first. With `stream: true` each call arrives in two deltas, as from OpenAI: first `id` and name, then the complete arguments.
- Send the calls back as an assistant message with the same `tool_calls`, and each result as a message with `role: "tool"` and `tool_call_id`.
- `tool_choice`: `auto` (default), `none`, `required`, or one tool by name. With `required` or a name, Studio begins the call for the model, so an answer without a call is very unlikely but not impossible.
- Arguments are read by the types in `parameters` (number, boolean, list, object, text). Studio does not check more: a missing or wrong argument is passed on, and the program should answer with an error the model can read.
- At most 128 tools, with 200,000 characters of descriptions together.
- Tools work with models whose chat template knows them. All chat models of Studio's catalog do (Qwen3.5 and Qwen3.6). With another model you get `400 tools_unsupported` instead of an answer that only looks like a call.
- A call the model wrote only halfway gives `422 invalid_model_output`, or `finish_reason: "length"` if the limit was reached. An answer that only writes about `<tool_call>` stays text.

**Long conversations.** An agent sends the whole conversation with every step. Studio does not read again what is the same as in the request before, counted from the start: llama.cpp does this by itself, and with MLX Studio keeps the last long conversation (from about 1,000 tokens) in memory for up to ten minutes. `usage.prompt_tokens_details.cached_tokens` says how much that was. A change of the model or little free memory ends it, and with llama.cpp also a chat in the app in between.

## Coding agents

What you can expect: such programs were made for much larger models. Their first request alone has 5,000 to 25,000 tokens. The model has to read them before it writes the first word, which can take from seconds to minutes depending on your computer. Small models often choose the wrong tool or lose the thread; use the largest model your computer runs well, and give small, clear tasks. The model must have a context of at least 32,000 tokens, better 64,000 or more. **Every program you connect acts with your rights, on what a local model decides.** Leave its questions for permission switched on.

Settings › Local API shows the values for both programs ready to copy.

### DeepSeek Harness (dsh)

**Not tried with the real program.** Studio's side is tested with requests in this form. What dsh needs was read in its documentation on 29 December 2026 and can have changed. Add a custom provider with:

| Setting | Value |
|---|---|
| base URL | `http://127.0.0.1:8790/v1` |
| `api` | `openai-completions` |
| `models` | must not be empty. The id must be exactly the `id` from `GET /v1/models` |
| context window | `context_length` from `GET /v1/models` |
| `apiKeyEnv` | the name of an environment variable with your token, for example `CFS_TOKEN`. dsh wants this entry for local servers, too |

- dsh works only with tool calling, so the model has to know tools (see above). Its first request has about 5,000 tokens with about 25 tools.
- After you switch to another chat model in Studio, change the id in dsh.
- dsh can upload session logs to its maker. `DSH_TELEMETRY_MODE=DISABLED` in the environment switches that off.

### Claude Code

Claude Code speaks the Anthropic form. The address has no `/v1`:

```bash
export ANTHROPIC_BASE_URL=http://127.0.0.1:8790
export ANTHROPIC_AUTH_TOKEN="$CFS_TOKEN"
export ANTHROPIC_MODEL=local
export ANTHROPIC_DEFAULT_HAIKU_MODEL=local
export ANTHROPIC_DEFAULT_SONNET_MODEL=local
export ANTHROPIC_DEFAULT_OPUS_MODEL=local
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
claude
```

- **What was tried:** Claude Code 2.1.358 on Linux with a stand-in for the model: one question, a tool call, its result and the streamed answer. **No real local model was used**, so nothing is known about how good or fast the work is. Other versions can need something Studio does not have.
- The first request had about 12,000 tokens with 12 tools. With more tools it is more.
- Claude Code assumes a context of its own models. When the conversation no longer fits, Studio answers `prompt is too long` with both numbers, also in a stream. Start a new session then, or shorten it with `/compact` before that.
- With `ANTHROPIC_BASE_URL` set, the questions and your code go to Studio. What else the program sends to Anthropic is decided by the program; `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` is its own switch for less of it.
- Tools that run at Anthropic (web search, for example), pictures and PDF files do not work here.

## Anthropic form

`POST /v1/messages` understands `messages` with `text`, `tool_use`, `tool_result` and `thinking` blocks, `system` as text or blocks, `max_tokens`, `stream`, `tools` with `input_schema`, `tool_choice` (`auto`, `any`, `tool`, `none`, with `disable_parallel_tool_use`), `temperature` and `thinking` (`{"type": "enabled"}` switches it on). `output_config.format` with a JSON schema works without streaming and without tools.

- Any model name is accepted. The active chat model answers, and the response names it.
- `anthropic-version` and `anthropic-beta` are ignored, and so are `top_p`, `top_k`, `stop_sequences`, `metadata` and `cache_control`.
- Pictures, documents and tools that run at Anthropic give `400`.
- Streams have the usual events (`message_start`, `content_block_start`, `content_block_delta`, `content_block_stop`, `message_delta`, `message_stop`), and `ping` while Studio waits or loads the model.
- `count_tokens` is an estimate, usually a little high.
- Errors have the Anthropic shape: `{"type": "error", "error": {"type": "...", "message": "..."}}`.

## JSON output

With `response_format`, a request without streaming gets an answer that Studio has checked:

- `{"type": "json_object"}`: the answer is one JSON object.
- `{"type": "json_schema", "json_schema": {"name": "...", "schema": {...}}}`: the answer also matches your schema.

Studio only asks the model for this form; it does not force it while the model writes. If the check fails, Studio asks the model once more. If that fails too, you get `422 invalid_model_output`. If the answer was cut off at `max_tokens`, you get `422 output_truncated`.

A schema may use types, required and optional fields, lists, `enum`, `const`, limits for numbers, lengths and counts, `anyOf`, `oneOf`, `allOf` and `$ref` to a supported schema inside the same schema. An unsupported rule gives `400` and names it. Notes such as `description` are ignored.

With `stream: true` or together with `tools`, every `response_format` other than `text` gives `400`.

## Limits

| Limit | Value |
|---|---|
| Requests | 240 per minute |
| Running at the same time | 1 answer, plus up to 4 waiting; more gives `429` |
| Request size | 4 MiB |
| Answer length | 8192 tokens (`max_tokens` is capped) |
| Messages per request | 2000 |
| Tools per request | 128, with 200,000 characters of descriptions together |
| Embedding inputs | 64 texts of at most 1000 tokens and 8000 characters |
| Wrong tokens | more than 10 per minute block the API for 60 seconds (`429`) |

The context window is the one of the active chat model in Studio; a request whose messages plus `max_tokens` do not fit gets `400 context_length_exceeded`. Answers wait while an image job runs, because only one large model fits in memory at a time; Studio's own chats and images go first.

## Security

- The API listens on the same address as Studio: only `127.0.0.1` / `::1`. Other computers on the network cannot reach it.
- Requests need the token. It is stored in Studio's data folder (`data/local-api.json`, older installs `daten/lokale-api.json`) with permissions only for your user, next to the port Studio uses, and never appears in backups, exports, diagnostics or logs. **New token …** in Settings › Local API makes the old token invalid at once. Turning the API off makes `/v1` answer `404` as if it did not exist.
- **Browsers are blocked.** Any request with an `Origin` header, a `Sec-Fetch-Site` header other than `none`, or a `Sec-Fetch-Mode` header gets `403`, and so does every `OPTIONS` request. One exception: `Sec-Fetch-Mode: cors` alone, without the other `Sec-Fetch` headers, is what programs with Node.js send; browsers always send them together. Studio sends no CORS headers. A web page you visit therefore cannot use the API, even if it guessed the token.
- The `Host` header must name the local address (`127.0.0.1`, `localhost` or `[::1]` with Studio's port), as for the app itself (`421` otherwise).
- The log records only method, path, status and duration, never the content of a request. A long conversation stays in memory for up to ten minutes, never on the disk.
- Every program you give the token to can use your chat model as long as the API is on. Programs running as your user can also read the token file, or ask Studio for the token like the settings page does (`GET /api/local-api/token`), because Studio has no login. Programs of another account of this computer get `403` for everything, also with the token; see [SECURITY.md](../SECURITY.md) for what Studio does and does not protect against.

## Errors

Under `/v1/messages` and all paths below it, errors have the [Anthropic shape](#anthropic-form), everywhere else the OpenAI shape `{"error": {"message": "...", "type": "...", "code": "...", "param": null}}`. The message is in the language set in Studio.

| Status | `code` | Meaning |
|---|---|---|
| 400 | `invalid_request` | The request is not valid JSON or a field is wrong. |
| 400 | `unsupported_content` | Images or other non-text content in `messages`. |
| 400 | `n_unsupported` | `n` greater than 1. |
| 400 | `tools_unsupported` | The active chat model cannot call tools, or writes calls in a form Studio does not know. |
| 400 | `context_length_exceeded` | Messages plus `max_tokens` do not fit into the model's context, or a text is too long for the embedding model. |
| 401 | `invalid_api_key` | Missing or wrong token (with `WWW-Authenticate: Bearer`). |
| 403 | `browser_request` | The request came from a browser (Origin or Sec-Fetch headers, or `OPTIONS`). |
| 404 | `not_enabled` | The API is off in Settings › Local API. |
| 404 | `model_not_found` | `/v1/embeddings` without an embedding model, or a name that `GET /v1/models` does not list. |
| 404 | `not_found` | An unknown path under `/v1`. |
| 413 | `too_large` | The request is larger than 4 MiB. |
| 422 | `invalid_model_output` | The answer is not the requested JSON, also not after a second try, or a tool call is not readable. |
| 422 | `output_truncated` | The answer was cut off at `max_tokens` before the JSON was complete. |
| 429 | `rate_limited` | Too many requests, too many waiting, or too many wrong tokens. See `Retry-After`. |
| 500 | `internal` | Something else went wrong; the Studio log has details. |
| 503 | `no_model` | No chat model is installed yet. |
| 503 | `stopped` | Studio stopped the answer before it was complete, for example because the API was switched off. |
| 503 | `update_pending` | An update is running or waits for a restart. See `Retry-After`. |
| 503 | `model_blocked` | The chat model cannot be loaded now (for example not enough free memory). |
