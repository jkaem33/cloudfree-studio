"""Chat model: the backend interface, the MLX backend and the service around it.

Backends (`LLMBackend`): `MlxBackend` here (Apple silicon, mlx-lm / mlx-vlm) and
`LlamaCppBackend` in `llm_llamacpp.py` (llama.cpp's `llama-server`, GGUF files, every
platform). `llm_backends.create_llm_backend` picks one. `LLMService` owns the state
machine (unloaded | loading | ready | generating), idle unloading and the workbench
rule, the same for every backend.

MLX, checked against mlx-lm 0.32.2 / mlx 0.32.5:
- `mlx_lm.load(path) -> (model, TokenizerWrapper)`
- `TokenizerWrapper.apply_chat_template(messages, add_generation_prompt=True,
  tokenize=False, enable_thinking=bool)`; the Qwen3.6 template ends with
  "<think>\\n" (thinking on) or "<think>\\n\\n</think>\\n\\n" (thinking off).
  With thinking on, the output therefore starts *inside* the thinking block.
- `mlx_lm.stream_generate(model, tokenizer, prompt, max_tokens=..., sampler=...)`
  yields `GenerationResponse(text, generation_tokens, generation_tps, ...)`.
- `mlx_lm.sample_utils.make_sampler(temp, top_p, top_k=...)`
- Free memory: `mx.clear_cache()` (mx.metal.clear_cache is deprecated).
- `mlx_lm.sample_utils.make_logits_processors(presence_penalty=..., presence_context_size=...)`
  (penalty against repetition loops, Qwen recommends 1.5).
- Prompt cache (lab 2026-12-16, test k): `mlx_lm.models.cache.make_prompt_cache(model)`,
  `stream_generate(..., prompt=<token list>, prompt_cache=cache)`. The Qwen3.6 cache
  (30 x ArraysCache + 10 x KVCache) cannot be trimmed. The next user message is therefore
  appended as raw tokens (`<|im_end|>` if needed, `\\n<|im_start|>user\\n...<|im_end|>\\n
  <|im_start|>assistant\\n` + thinking head); rendering the template again breaks the prefix.
  After an answer the cache holds the prompt + all generated tokens (generate_step puts
  every emitted token into the cache before it is emitted). A mark (`_Mark`) keeps the state
  right before the last question, so the answer can be written again or the question changed.
- `prompt_progress_callback` (generate_step) runs between the parts of a prompt (2048 tokens)
  and may raise: that is Stop while reading. mlx-vlm 0.8.6 has no such callback.
- Images in the chat (lab 2026-12-16, test i): Qwen3.6 ships an image encoder
  (`vision_config`, 333 `vision_tower` tensors). `mlx_vlm.load(path) -> (model, processor)`,
  `mlx_vlm.apply_chat_template(processor, model.config, messages, num_images=n,
  enable_thinking=bool)` with content lists `[{"type": "image"}, ..., {"type": "text"}]` and
  `mlx_vlm.stream_generate(model, processor, prompt, image=[paths], max_tokens=...,
  temperature=..., top_p=..., top_k=...)`; streaming and thinking as with mlx-lm, footprint 23.0 GB.
  Studio loads Qwen through mlx-vlm ("image mode") only when a chat contains images:
  text chats stay on the proven mlx-lm path with the prompt cache. While image mode is
  loaded it also answers plain text messages (without prompt cache) until Qwen is unloaded.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterator, Protocol, Sequence

from . import i18n, platform_support
from .chat_template import Stopped, TemplateProcess
from .config import clamp_idle_minutes
from .i18n import msg
from .prefix_cache import SHARED_SECONDS, SharedPrefix
from .tokenizer_check import check_tokenizer
from .visible_text import Changed, Marks, Written
from .workbench import Holder, Workbench

log = logging.getLogger(__name__)

i18n.register({
    "llm.busy": {
        "en": "The chat model is busy right now. Unloading works as soon as the answer is finished.",
        "de": "Das Chatmodell ist gerade beschäftigt. Entladen geht, sobald die Antwort fertig ist.",
    },
    "llm.loading": {"en": "The chat model is loading.", "de": "Das Chatmodell lädt."},
    "llm.unloading": {"en": "The chat model is being unloaded.", "de": "Das Chatmodell wird entladen."},
    "llm.model_missing": {"en": "Model folder missing: {path}", "de": "Modellordner fehlt: {path}"},
    "llm.no_vision": {
        "en": "This model cannot look at images: its part for images is missing.",
        "de": "Dieses Modell kann keine Bilder ansehen: Sein Teil für Bilder fehlt.",
    },
    "llm.not_loaded": {"en": "Model not loaded", "de": "Modell nicht geladen"},
    "llm.unresponsive": {
        "en": "The chat model stopped responding, so Studio closed it. With the next try it starts fresh.",
        "de": "Das Chatmodell hat nicht mehr reagiert, deshalb hat Studio es beendet. Beim nächsten Versuch startet es neu.",
    },
    "llm.images_need_vision": {
        "en": "For images, the chat model must be loaded in image mode.",
        "de": "Für Bilder muss das Chatmodell im Bildmodus geladen sein.",
    },
    "llm.llama.context_full": {
        "en": "The chat is longer than what the model can keep in view. Summarize it and continue in a new chat.",
        "de": "Der Chat ist länger, als das Modell im Blick behalten kann. Fass ihn zusammen und mach in einem neuen Chat weiter.",
    },
})

# Answer length: 8k without thinking, 16k with thinking (thinking text and answer together).
# If an answer ends at this limit (finish_reason "length"), Studio shows
# "Answer cut off" with "Continue".
MAX_TOKENS = 8192
MAX_TOKENS_THINKING = 16384
# Thinking levels. "short": after this many tokens the closing text ends the thinking and the answer
# begins. The text is the one from Qwen's documentation; with Qwen's tokenizer it has 25 tokens.
THINKING_LEVELS = ("off", "short", "full")
THINKING_BUDGET_SHORT = 1024
THINKING_CLOSING = (
    "\n\nConsidering the limited time by the user, I have to give the solution based on the thinking directly now."
    "\n</think>\n\n"
)
THINKING_CLOSING_TOKENS = 25
TOOL_CALL = "<tool_call>"
# Upper limit for the context of one chat. Qwen3.6 could do more, but the memory for
# the history grows with it (roughly 2.6 GB at 128k next to a ~20 GB model).
CONTEXT_LIMIT = 65536
# A borrowed model waits this long for the next step that uses it, then its memory is free again
GUEST_SECONDS = 20
# A model loaded while somebody was typing goes after this time if no question came
PRELOAD_SECONDS = 180
# What a chat model is taken to need if the catalog does not know it (Studio.chat_memory): roughly a text Qwen
TEXT_MEMORY_BYTES = 20 * 1024**3
# From this share on, Studio suggests "Summarize and continue in a new chat"
CONTEXT_WARN = 0.75

# Answer style ("Precise / Normal / Creative"). Normal with thinking = Qwen's recommendation
# from generation_config.json (1.0/0.95/20); presence_penalty is the penalty against
# repetition loops (Qwen recommends 0-2, 1.5 for quantized models). In mlx-lm (and
# llama.cpp, `repeat_last_n`) it works over a window of the last tokens, not the whole answer.
SAMPLER_PROFILES: dict[str, dict[bool, dict[str, float]]] = {
    "praezise": {
        False: {"temp": 0.3, "top_p": 0.8, "top_k": 20, "presence_penalty": 0.0},
        True: {"temp": 0.6, "top_p": 0.95, "top_k": 20, "presence_penalty": 0.0},
    },
    "normal": {
        False: {"temp": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 1.5},
        True: {"temp": 1.0, "top_p": 0.95, "top_k": 20, "presence_penalty": 1.5},
    },
    "kreativ": {
        False: {"temp": 1.0, "top_p": 0.95, "top_k": 40, "presence_penalty": 1.5},
        True: {"temp": 1.0, "top_p": 0.95, "top_k": 40, "presence_penalty": 1.5},
    },
}
DEFAULT_PROFILE = "normal"
PRESENCE_CONTEXT = 64


def sampling_for(profile: str | None, thinking: bool) -> dict[str, float]:
    table = SAMPLER_PROFILES.get(profile or DEFAULT_PROFILE, SAMPLER_PROFILES[DEFAULT_PROFILE])
    return dict(table[bool(thinking)])


def thinking_level(thinking: bool | None, level: str | None) -> str | None:
    """The level a request asks for: `level`, else the plain switch (on = full). None: it says nothing."""
    if level in THINKING_LEVELS or thinking is None:
        return level
    return "full" if thinking else "off"


def max_tokens_for(level: str) -> int:
    if level == "short":
        return MAX_TOKENS + THINKING_BUDGET_SHORT + THINKING_CLOSING_TOKENS
    return MAX_TOKENS_THINKING if level == "full" else MAX_TOKENS

# German texts as constants only for old imports; the UI text comes from msg("llm.busy")
BUSY_DETAIL = msg("llm.busy", "de")
UNLOAD_LABEL = msg("llm.unloading", "de")

PROMPT_HELPER_SYSTEM = (
    "You turn a short image idea (often written in German) into one detailed English "
    "prompt for the text-to-image model Qwen Image 2.1. Describe the subject, the "
    "composition and framing, the lighting, the camera and lens, materials and "
    "textures, colors and the mood. If the image should contain written text, give "
    "that text verbatim in double quotes, in its original language. Write natural, "
    "flowing English sentences, about 60 to 120 words. Output only the prompt itself: "
    "no preface, no title, no explanation, no surrounding quotes."
)


@dataclass
class Chunk:
    text: str
    tokens: int = 0
    tps: float = 0.0
    prompt_tokens: int = 0
    finish_reason: str | None = None
    # Tokens in the context after this chunk (prompt cache + generated); None = unknown
    context_tokens: int | None = None
    # The thinking was ended by `thinking_budget`, not by the model
    thinking_cut: bool = False
    # The model has a token for the end of its thinking and has not given it yet: `</think>` in the text is only spelled out
    thinking_open: bool = False


@dataclass
class CacheUse:
    """Prompt cache for one chat.

    `key` is the fingerprint of the history *before* the new user message. If it matches
    the cache held, the backend only appends `append_user` as raw tokens (warm). Otherwise
    it computes the whole prompt again (cold) and then holds the cache of this chat until
    `commit_cache` confirms it with the new fingerprint. Backends with their own prefix
    cache (llama.cpp) may ignore it. A backend may also go back to the state right before
    the last question if `key` is the fingerprint of that state (regenerate, changed question).
    """

    chat_id: str
    key: str | None = None
    append_user: str | None = None
    thinking: bool = False
    # Local API: no chat. The prompt goes on from an earlier one that begins with the same tokens (prefix_cache.py)
    prefix: bool = False


class LLMBackend(Protocol):
    """What `LLMService` needs from a chat backend. All calls run in one worker thread.

    Required: `load()`, `unload()`, `render_prompt(messages, enable_thinking, tools=None)`
    (the chat template applied, ending with the assistant head) and
    `stream(prompt, max_tokens, *, sampling=None, cache=None, images=None)` yielding
    `Chunk`s whose text may contain `<think>...</think>` (split by `ThinkParser`).

    Optional (looked up with getattr): `backend_id` ("mlx" | "llamacpp"),
    `display_name` (model name for the UI), `mode` ("text" | "vision" | None),
    `vision_available()`, `load(vision=True)`, `commit_cache(chat_id, key)`,
    `forget(chat_id)` (drop what is kept of a deleted chat),
    `read_ahead(messages, tools, cache, stop, limit, first)` (see `MlxBackend.read_ahead`),
    `images_in_text_mode` (True: images work without reloading, see `ensure_loaded`),
    `vision_only` (True: there is no text mode to reload into, see `text_reload`),
    `accepts_stop` (True: `stream(..., stop=threading.Event)` aborts promptly),
    `render_stops` (True: `render_prompt(..., stop=...)` raises `Stopped` as soon as `stop` is set),
    `tells_reading` (True: `stream(..., on_read=f)` calls `f(tokens read, tokens of the prompt)` while it reads),
    `vision_tools` (True: tools work while images are in the prompt),
    `limits_thinking()` (True: `stream(..., thinking_budget=n)` ends the thinking after n tokens),
    `thinking_first` (True: with `stream(..., in_thinking=True)`, for a prompt that ends inside the thinking, a model that
    ends its turn there still writes its answer),
    `as_text(text)` (the marks of the chat template in it as ordinary text; `render_prompt` does that by itself),
    `changed` (what both changed since `render_prompt` began; the answer gets it back),
    `alive()` (False: the backend died while loaded, e.g. a crashed subprocess),
    `close()` (stop everything on server shutdown) and `pids()` (child processes).
    """

    def load(self) -> None: ...
    def unload(self) -> None: ...
    def render_prompt(self, messages: list[dict[str, str]], enable_thinking: bool) -> str: ...
    def stream(self, prompt: str, max_tokens: int) -> Iterator[Chunk]: ...


@dataclass
class _Mark:
    """The cache right before the last question. Keys and values stay in the cache itself."""

    key: str  # fingerprint of the history up to here
    position: int
    states: list[list[Any] | None]  # per layer: the arrays of an ArraysCache, None for a KVCache


@dataclass
class _Session:
    chat_id: str
    cache: Any
    tokens: list[int]
    key: str | None = None  # None: not confirmed yet (answer running or aborted)
    mark: _Mark | None = None
    # `read_ahead` was interrupted: these tokens are still to be read before `key` holds
    rest: list[int] = field(default_factory=list)
    # Only for the local API (prefix_cache.py): several places the cache can go back to
    marks: list[_Mark] = field(default_factory=list)


class _Interruptible(list):
    """A prompt cache for mlx-vlm. It goes through the list for each part of the prompt, and there a Stop ends the reading."""

    stop: threading.Event | None = None

    def __iter__(self):
        if self.stop is not None and self.stop.is_set():
            raise Stopped
        return super().__iter__()


@dataclass
class _Seen:
    """What mlx-vlm holds after an answer about pictures, so the next question does not make it read them again."""

    chat_id: str
    images: list[str]
    text: str  # prompt and answer
    state: Any  # mlx_vlm.PromptCacheState: it compares the tokens itself and reads everything if they differ
    key: str | None = None  # None: not confirmed yet


class ContextFull(RuntimeError):
    """The prompt has more tokens than the context. Raised before any of it is read: what the cache holds stays right.

    `tokens`: (tokens it has, tokens there are). Whoever counted may have stopped at the limit."""

    def __init__(self, tokens: int, limit: int) -> None:
        super().__init__(msg("llm.llama.context_full"))
        self.tokens = max(tokens, limit + 1), limit


class BackendGone(RuntimeError):
    """The program of the chat model ended by itself. The next question loads the model again. The text says so."""


class Unresponsive(BackendGone):
    """It hung, so Studio ended it."""


# A prompt from this length on tells how far its reading is, and so often
READING_MIN_TOKENS = 1500
READING_SECONDS = 1.0

IM_END = "<|im_end|>"
# Said outright: without it the library asks in the terminal whether it may run the program a model names in `auto_map`
NO_FOREIGN_CODE = {"trust_remote_code": False}


def append_suffix(user_text: str, thinking: bool, closed: bool) -> str:
    """Raw text for the next user message behind a held cache (ChatML), trimmed as in the template."""
    head = "<think>\n" if thinking else "<think>\n\n</think>\n\n"
    return (
        ("" if closed else IM_END)
        + f"\n<|im_start|>user\n{user_text.strip()}{IM_END}\n<|im_start|>assistant\n"
        + head
    )


def _penalty_with_context(penalty: Callable, held: list[int]) -> Callable:
    """mlx-lm shows the penalty only the tokens of this call; the window also covers what the cache holds."""
    if not held:
        return penalty
    import mlx.core as mx

    before = mx.array(held)

    def process(tokens: Any, logits: Any) -> Any:
        return penalty(tokens if len(tokens) >= PRESENCE_CONTEXT else mx.concatenate([before, tokens]), logits)

    return process


def names_of(tools: list[dict[str, Any]]) -> list[str]:
    """The names a thinking may plan a call with: the tools and the choices of `name` (the skills)."""
    out = []
    for f in (t["function"] for t in tools):
        name = ((f.get("parameters") or {}).get("properties") or {}).get("name") or {}
        out += [f["name"], *name.get("enum", [])]
    return out


def unplanned_tools(thinking: str, names: Sequence[str]) -> bool:
    """May a tool call not follow the cut? Qwen, cut off, likes to order a picture nobody asked for
    (measured: up to 44 % for some questions). If it wants a tool, it names it early in its thinking."""
    return bool(names) and not any(name in thinking for name in names)


class ThinkingBudget:
    """Logits processor of one answer: after `budget` tokens only the closing text can follow, unless
    the thinking ended before. After a cut, the tokens of `block(thinking)` cannot follow either.
    Everything stays lazy: only the thinking is read back, once, at the cut."""

    def __init__(
        self, budget: int, closing: list[int], end: int, block: Callable[[list[int]], list[int]] | None = None
    ) -> None:
        self.budget, self.closing, self.end = budget, closing, end
        self._block = block
        self._blocked: list[int] | None = None
        self._start: int | None = None

    def __call__(self, tokens: Any, logits: Any) -> Any:
        if self._start is None:
            self._start = tokens.size  # the prompt, or with a held cache only its last part
        n = tokens.size - self._start - self.budget
        if n < 0:
            return logits
        import mlx.core as mx

        if n >= len(self.closing):
            if self._blocked is None:
                thought = tokens[self._start : self._start + self.budget].tolist()
                self._blocked = self._block(thought) if self._block and self.end not in thought else []
            for token in self._blocked:
                logits = mx.where(mx.arange(logits.shape[-1]) == token, -mx.inf, logits)
            return logits
        ended = mx.any(tokens[self._start : self._start + self.budget] == self.end)
        forced = mx.where(mx.arange(logits.shape[-1]) == self.closing[n], 0.0, -mx.inf).astype(logits.dtype)
        return mx.where(ended, logits, forced)

    def cut(self, written: list[int]) -> bool:
        return len(written) > self.budget and self.end not in written[: self.budget]


class ThinkingFirst:
    """Logits processor of one answer: a model that wants to end its turn inside its thinking ends only the thinking,
    and goes on with the answer. Without this the person gets no answer at all. `turn`: the tokens that end a turn."""

    def __init__(self, end: int, turn: Sequence[int]) -> None:
        self.end, self.turn = end, list(turn)
        self._start: int | None = None

    def __call__(self, tokens: Any, logits: Any) -> Any:
        import mlx.core as mx

        if self._start is None:
            self._start = tokens.size
        ended = mx.any(tokens[self._start :] == self.end)
        ids = mx.arange(logits.shape[-1])
        wish = mx.logsumexp(logits[..., mx.array([self.end, *self.turn])], axis=-1, keepdims=True)
        leaves = mx.any(ids[:, None] == mx.array(self.turn)[None], axis=-1)
        return mx.where(ended, logits, mx.where(ids == self.end, wish, mx.where(leaves, -mx.inf, logits)).astype(logits.dtype))


class MlxBackend:
    """MLX model (Apple silicon). All calls run in the same worker thread."""

    backend_id = "mlx"
    accepts_stop = True
    tells_reading = True
    thinking_first = True

    def __init__(self, model_dir: Path, display_name: str | None = None) -> None:
        self.model_dir = Path(model_dir)
        # None: the UI shows config.MODEL_NAME
        self.display_name = display_name
        self.model = None
        self.tokenizer = None
        # mlx-vlm: processor (image preprocessing + tokenizer), image mode only
        self.processor = None
        # "text" (mlx-lm) | "vision" (mlx-vlm) | None (not loaded)
        self.mode: str | None = None
        # Prompt cache, for one chat only (the one used last)
        self.session: _Session | None = None
        self.seen: _Seen | None = None  # the same in image mode
        # The conversation of an agent over the local API, beside the one of the chat
        self.shared = SharedPrefix(self)
        self._vision: bool | None = None
        self._vision_only: bool | None = None
        # Applies the chat template of a model from outside the catalog and its tokenizer (chat_template.py)
        self._templates: Any = None
        self._marks: tuple[Any, Marks] | None = None  # for this tokenizer

    @property
    def render_stops(self) -> bool:
        """The chat template and the tokenizer are not from the catalog: they run in a process that can be ended."""
        own = os.environ.get("STUDIO_MODEL_DIR")
        return self.model_dir.name.startswith("hf-") or bool(own) and Path(own).expanduser() == self.model_dir

    def _template_process(self, mode: str) -> Any:
        if self._templates is None or self._templates.mode != mode:
            self.close()
            self._templates = TemplateProcess(self.model_dir, mode)
        return self._templates

    @contextmanager
    def _templates_beside(self, mode: str) -> Iterator[None]:
        """Start the process of the chat template while the weights load, so the first message does not wait for it."""
        if self.render_stops:
            self._template_process(mode).start()
        try:
            yield
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """End the process of the chat template; the next message starts it again."""
        if self._templates is not None:
            self._templates.unload()

    @property
    def vision_only(self) -> bool:
        """A Hub model whose architecture has no MLX-LM text loader: it always runs in image mode."""
        if self._vision_only is None:
            if not self.model_dir.name.startswith("hf-") or not self.vision_available():
                return False
            import json

            from .compatibility import mlx_architectures
            arch = json.loads((self.model_dir / "config.json").read_text(encoding="utf-8")).get("model_type")
            self._vision_only = arch not in mlx_architectures() or arch in ("llava", "idefics3", "mllama", "glm4v")
        return self._vision_only

    def vision_available(self) -> bool:
        """Does the model have an image encoder and is mlx-vlm installed? (without loading)"""
        if self._vision is None:
            self._vision = vision_capable(self.model_dir)
        return self._vision

    def _ensure_tokenizer(self) -> None:
        if self.tokenizer is None:
            from mlx_lm.utils import load_tokenizer

            self.tokenizer = load_tokenizer(self.model_dir, NO_FOREIGN_CODE)

    def load(self, vision: bool = False) -> None:
        if not platform_support.mlx_supported():
            # An MLX model on Windows/Linux: say so instead of an ImportError
            raise RuntimeError(msg("platform.mlx_mac_only"))
        if not self.model_dir.is_dir():
            raise FileNotFoundError(msg("llm.model_missing", path=self.model_dir))
        vision = vision or self.vision_only
        if self.model is None and self.render_stops:
            check_tokenizer(self.model_dir)
        if vision:
            if self.model is not None and self.mode == "vision":
                return
            if not self.vision_available():
                raise RuntimeError(msg("llm.no_vision"))
            if self.model is not None:
                # Memory rule: never two versions of Qwen in memory at the same time
                self.unload()
            from mlx_vlm import load as vlm_load

            with self._templates_beside("vision"):
                model, processor = vlm_load(str(self.model_dir))
            self.model = model
            self.processor = processor
            self.tokenizer = getattr(processor, "tokenizer", processor)
            self.mode = "vision"
            return
        if self.model is not None:
            return  # text works in image mode too
        from mlx_lm import load

        with self._templates_beside("text"):
            model, tokenizer = load(str(self.model_dir), NO_FOREIGN_CODE)
        self.model = model
        self.tokenizer = tokenizer
        self.processor = None
        self.mode = "text"

    def unload(self) -> None:
        self.close()
        if self.model is None and not platform_support.mlx_supported():
            return  # never loaded (no MLX on this platform): nothing to free
        import mlx.core as mx

        model = self.model
        if self.mode == "vision":
            # The processor's tokenizer belongs to mlx-vlm; for text, mlx-lm loads its own
            self.tokenizer = None
        self.model = None
        self.processor = None
        self.mode = None
        self.drop_cache()
        del model
        # The weights are released from here on; cleaning up is optional and must not
        # keep the state at "ready".
        try:
            gc.collect()
            mx.clear_cache()
        except Exception:  # noqa: BLE001
            log.exception("Cleanup after unloading failed")

    def render_prompt(
        self, messages: list[dict[str, Any]], enable_thinking: bool, tools: list[dict[str, Any]] | None = None,
        stop: threading.Event | None = None,
    ) -> str:
        if not self.render_stops:
            self._ensure_tokenizer()
        marks = self._own_marks()
        messages, tools = marks.messages(messages, tools), marks.within(tools)
        if self.render_stops:
            return self._template_process(self.mode or "text").render(messages, enable_thinking, tools, stop)
        if self.mode == "vision" and self.model is not None and self.processor is not None:
            return self._vision_prompt(messages, enable_thinking, tools)
        extra: dict[str, Any] = {"tools": tools} if tools else {}
        return self.tokenizer.apply_chat_template(
            [_template_message(m) for m in messages],
            add_generation_prompt=True,
            tokenize=False,
            enable_thinking=enable_thinking,
            **extra,
        )

    @property
    def vision_tools(self) -> bool:
        """mlx-vlm hands tools, calls and results to the chat template as they are. A model that exists only in image mode
        is from outside the catalog: nobody knows what its template makes of them."""
        return not self.vision_only

    def _vision_prompt(
        self, messages: list[dict[str, Any]], enable_thinking: bool, tools: list[dict[str, Any]] | None = None
    ) -> str:
        """Chat template through mlx-vlm; images are image markers before the text of their message."""
        from mlx_vlm import apply_chat_template

        prompt, total = vision_messages(messages)
        return apply_chat_template(
            self.processor, self.model.config, prompt, num_images=total, enable_thinking=enable_thinking,
            **({"tools": tools} if tools else {}),
        )

    def _encode(self, text: str) -> list[int]:
        if self.render_stops:  # an expression of the tokenizer may never end
            return self._template_process(self.mode or "text").encode(text)
        self._ensure_tokenizer()
        return list(self.tokenizer.encode(text, add_special_tokens=False))

    def _own_marks(self) -> Marks:
        if self._marks is None or self._marks[0] is not self.tokenizer:
            self._marks = self.tokenizer, Marks.of(self.tokenizer)
        return self._marks[1]

    def as_text(self, text: str) -> str:
        return self._own_marks().text(text)

    @property
    def changed(self) -> Changed:
        return self._own_marks().changed

    @staticmethod
    def room(tokens: int) -> int:
        """Tokens left for the answer behind a prompt of this length, as in llama.cpp: a long chat gets a shorter answer."""
        if tokens >= CONTEXT_LIMIT:
            raise ContextFull(tokens, CONTEXT_LIMIT)
        return CONTEXT_LIMIT - tokens

    def limits_thinking(self) -> bool:
        """The end of the thinking must be one token, or `ThinkingBudget` cannot see it."""
        return self._thinking_end() is not None

    def _thinking_end(self) -> int | None:
        ids = self._encode(ThinkParser.CLOSE)
        return ids[0] if len(ids) == 1 else None

    def _thinking_budget(self, budget: int | None, tool_names: Sequence[str]) -> ThinkingBudget | None:
        if budget is None:
            return None

        def block(thought: list[int]) -> list[int]:
            call = self._encode(TOOL_CALL)
            return call if len(call) == 1 and unplanned_tools(self.tokenizer.decode(thought), tool_names) else []

        return ThinkingBudget(budget, self._encode(THINKING_CLOSING), self._encode(ThinkParser.CLOSE)[0], block)

    def _thinking_first(self, in_thinking: bool) -> ThinkingFirst | None:
        end = self._thinking_end() if in_thinking else None
        if end is None:
            return None
        ends = getattr(self.tokenizer, "eos_token_ids", None)  # in image mode a tokenizer of transformers: one number, not a set
        turn = {ends} if isinstance(ends, int) else set(ends or ())
        turn |= {ids[0] for mark in (IM_END, "<|endoftext|>") if len(ids := self._encode(mark)) == 1}
        return ThinkingFirst(end, sorted(turn - {end})) if turn - {end} else None

    def _continuation(self, prompt: str, tokens: list[int], cache: CacheUse) -> list[int] | None:
        if self.model_dir.name.startswith("hf-"):
            # A different chat template may rewrite earlier turns or omit reasoning.
            # Only reuse a cache that is an exact prefix of the new token sequence.
            full = self._encode(prompt)
            return full[len(tokens):] if len(full) > len(tokens) and full[:len(tokens)] == tokens else None
        return self._encode(append_suffix(self.as_text(cache.append_user or ""), cache.thinking, self._closed(tokens)))

    def _closed(self, tokens: list[int]) -> bool:
        if not tokens:
            return True
        return self.tokenizer.decode(tokens[-1:]) == IM_END

    def commit_cache(self, chat_id: str, key: str) -> bool:
        """Link the cache to the new history after a saved answer."""
        s = self.seen if self.mode == "vision" else self.session
        if s is None or s.chat_id != chat_id:
            return False
        s.key = key
        return True

    def drop_cache(self) -> None:
        self.session = self.seen = None
        self.shared.drop()

    def drop_prefix(self) -> None:
        """Free the held conversation of the local API; the one of the chat stays."""
        if self.shared.session is None:
            return
        import mlx.core as mx

        self.shared.drop()
        mx.clear_cache()

    def forget(self, chat_id: str) -> None:
        """Drop the cache of a deleted chat."""
        held = [s for s in (self.session, self.seen) if s is not None]
        if not any(s.chat_id == chat_id for s in held):
            return
        import mlx.core as mx

        self.session = self.seen = None
        del held
        mx.clear_cache()

    def _open_session(
        self, prompt: str, cache: CacheUse, progress: Callable[[int, int], None]
    ) -> tuple[_Session, list[int], int]:
        """The session for this answer, the tokens still to read, and how many were read here already."""
        session = self.session
        if (session is not None and session.chat_id == cache.chat_id
                and cache.key is not None and cache.append_user is not None):
            if session.key != cache.key and session.mark is not None and session.mark.key == cache.key:
                self._rewind(session, session.mark)
            if session.key == cache.key:
                read = len(session.rest)
                self._read_rest(session, progress)
                ids = self._continuation(prompt, session.tokens, cache)
                if ids is not None:
                    self.room(len(session.tokens) + len(ids))
                    self._set_mark(session, cache.key)
                    session.key = None  # valid again only after commit_cache
                    return session, ids, read
        ids = self._encode(prompt)
        self.room(len(ids))
        start = self._question_start(prompt, ids, cache)
        if session is None or not start or session.tokens + session.rest != ids[:start] or not self._can_mark(session):
            from mlx_lm.models.cache import make_prompt_cache

            # Cold: drop the old cache (also another chat's), new one for this chat
            session = self.session = None
            session = self.session = _Session(cache.chat_id, make_prompt_cache(self.model), [])
            if not self._can_mark(session):
                start = 0
            session.rest = ids[:start]
        # else the system message of a first question, read ahead with the same clock time
        session.chat_id, session.key = cache.chat_id, None
        read = len(session.rest)
        self._read_rest(session, progress)
        if start and cache.key is not None:
            self._set_mark(session, cache.key)
        return session, ids[start:], read

    def _question_start(self, prompt: str, ids: list[int], cache: CacheUse) -> int:
        """Where the last question begins in `ids`. 0: not certain, then there is no mark."""
        if cache.key is None or cache.append_user is None:
            return 0
        suffix = append_suffix(self.as_text(cache.append_user), cache.thinking, closed=True)
        if not prompt.endswith(IM_END + suffix):
            return 0
        tail = self._encode(suffix)
        start = len(ids) - len(tail)
        return start if start > 0 and ids[start:] == tail and self._closed(ids[:start]) else 0

    def _can_mark(self, session: _Session) -> bool:
        """Only caches whose earlier state is certain. Models from the search have their own chat template."""
        return not self.model_dir.name.startswith("hf-") and self.marks_allowed(session)

    @staticmethod
    def marks_allowed(session: _Session) -> bool:
        if not isinstance(session.cache, list):
            return False
        from mlx_lm.models.cache import ArraysCache, KVCache

        return bool(session.cache) and all(type(c) in (KVCache, ArraysCache) for c in session.cache)

    @staticmethod
    def cuts_anywhere(session: _Session) -> bool:
        """Only plain keys and values: such a cache can go back to any place, not only to a mark."""
        from mlx_lm.models.cache import KVCache

        return bool(session.cache) and all(type(c) is KVCache for c in session.cache)

    @staticmethod
    def mark_at(session: _Session, position: int) -> _Mark:
        return _Mark("", position, [None] * len(session.cache))

    def new_session(self) -> _Session:
        from mlx_lm.models.cache import make_prompt_cache

        return _Session("", make_prompt_cache(self.model), [])

    def _set_mark(self, session: _Session, key: str) -> None:
        session.mark = None
        if self._can_mark(session):
            session.mark = self.mark_here(session, key)

    @staticmethod
    def mark_here(session: _Session, key: str) -> _Mark:
        import mlx.core as mx
        from mlx_lm.models.cache import ArraysCache

        # Evaluated: otherwise the mark would hold on to the whole calculation before it
        mx.eval([c.state for c in session.cache])
        return _Mark(
            key, len(session.tokens), [list(c.cache) if type(c) is ArraysCache else None for c in session.cache]
        )

    @staticmethod
    def _rewind(session: _Session, mark: _Mark) -> None:
        """Back to the mark. What was read or written after it is overwritten by the next answer."""
        for c, states in zip(session.cache, mark.states, strict=True):
            if states is None:
                c.offset = mark.position
            else:
                c.cache = list(states)
        del session.tokens[mark.position:]
        session.key = mark.key

    def _read_rest(self, session: _Session, progress: Callable[[int, int], None]) -> None:
        """Read `session.rest` into the cache without writing an answer.

        After a stop the session holds what was read so far; going on from there reads the same parts."""
        if not session.rest:
            return
        import mlx.core as mx
        from mlx_lm.generate import generate_step, generation_stream, wired_limit

        rest, done = session.rest, 0

        def note(n: int, total: int) -> None:
            nonlocal done
            done = n
            progress(n, total)

        try:
            with wired_limit(self.model, [generation_stream]):
                for _ in generate_step(
                    mx.array(rest), self.model, max_tokens=0, prompt_cache=session.cache, prompt_progress_callback=note
                ):
                    pass
        finally:
            session.tokens.extend(rest[:done])
            session.rest = rest[done:]
        # The last token is only computed when somebody needs it: now, not with the question
        mx.eval([c.state for c in session.cache])

    def read_ahead(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, cache: CacheUse,
        stop: threading.Event, limit: int, first: bool,
    ) -> None:
        """Read what comes before the next question (the last of `messages` stands for it), text mode only.

        The cache is then as after a saved answer: `cache.key` matches. For the `first` question there is
        no key, because a key does not know the clock time in the system message: that text must be the same.
        Nothing is read if it is there already, from `limit` tokens on, or for a `first` question while the
        cache holds a chat: that chat is worth more than a system message."""
        if self.model is None or self.mode != "text" or self.model_dir.name.startswith("hf-"):
            return
        from mlx_lm.models.cache import make_prompt_cache

        def progress(done: int, total: int) -> None:
            if stop.is_set():
                raise Stopped

        try:
            prompt = self.render_prompt(messages, cache.thinking, tools, stop)
            ids = self._encode(prompt)
            ids = ids[: self._question_start(prompt, ids, cache)]
            if stop.is_set() or not 0 < len(ids) < limit:
                return
            session = self.session
            if first:
                if session is not None and (session.key is not None or session.mark is not None):
                    return
                there = session is not None and session.tokens + session.rest == ids
            else:
                there = session is not None and session.chat_id == cache.chat_id and (
                    session.key == cache.key or session.mark is not None and session.mark.key == cache.key)
            if not there:
                session = _Session(cache.chat_id, make_prompt_cache(self.model), [], None if first else cache.key, rest=ids)
                if not self._can_mark(session):
                    return
                self.session = session  # before reading: never the caches of two chats
            self._read_rest(session, progress)
        except Stopped:
            pass
        except BaseException as exc:
            self.session = None  # nobody knows what the cache holds
            # Only the kind of error: its text could quote the chat, and this one ends up in the log
            raise RuntimeError(type(exc).__name__) from None

    def _stream_vision(
        self, prompt: str, max_tokens: int, cfg: dict[str, float], images: list[str] | None,
        limit: ThinkingBudget | None, first: ThinkingFirst | None = None,
        cache: CacheUse | None = None, stop: threading.Event | None = None,
    ) -> Iterator[Chunk]:
        """With `cache`, a question after an answer about the same pictures goes on from there: neither they nor the chat
        are read again. With `stop`, reading ends after the part being read (2048 tokens)."""
        from mlx_vlm import stream_generate as vlm_stream_generate

        from .chat_images import TOKENS_PER_IMAGE

        images = list(images or [])
        # A held mlx-lm cache no longer fits. The one of mlx-vlm counts again after a whole answer
        self.session = None
        held = None
        if cache is not None:
            held, self.seen = self.seen, None
            if held is not None:
                prompt, held = self._after_seen(prompt, images, cache, held)
        # else a title or a hint beside the chat: what was read of the chat stays. mlx-vlm works out the positions of the
        # pictures anew when it goes on from there
        # mlx-vlm puts the tokens of the images in later, so they are only estimated here
        room = self.room(len(self._encode(prompt)) + TOKENS_PER_IMAGE * len(images or []))
        kwargs: dict[str, Any] = {
            "max_tokens": min(max_tokens, room),
            "temperature": cfg["temp"],
            "top_p": cfg["top_p"],
            "top_k": int(cfg["top_k"]),
        }
        if cfg.get("presence_penalty"):
            kwargs["presence_penalty"] = cfg["presence_penalty"]
            kwargs["presence_context_size"] = PRESENCE_CONTEXT
        if first is not None or limit is not None:
            kwargs["logits_processors"] = [p for p in (first, limit) if p is not None]  # mlx-vlm runs them after its own penalty
        state = None
        if (cache is not None or stop is not None) and not self.vision_only:
            from mlx_vlm import PromptCacheState
            from mlx_vlm.models.cache import make_prompt_cache

            state = held.state if held is not None else PromptCacheState()
            kwargs["prompt_cache"] = _Interruptible(make_prompt_cache(self.model.language_model))
            for part in (kwargs["prompt_cache"], state.cache):
                if isinstance(part, _Interruptible):
                    part.stop = stop
            if cache is not None:
                kwargs["prompt_cache_state"] = state
        said: list[str] = []
        seen: list[int] = []
        end = self._thinking_end()
        is_open = end is not None
        gen = vlm_stream_generate(self.model, self.processor, prompt, image=images or None, **kwargs)
        try:
            for r in gen:
                said.append(r.text)
                is_open = is_open and (r.token is None or int(r.token) != end)
                if limit is not None and r.token is not None:
                    seen.append(int(r.token))
                yield Chunk(
                    text=r.text,
                    tokens=r.generation_tokens,
                    tps=r.generation_tps,
                    prompt_tokens=r.prompt_tokens,
                    finish_reason=r.finish_reason,
                    context_tokens=(r.prompt_tokens + r.generation_tokens) or None,
                    thinking_cut=limit is not None and limit.cut(seen),
                    thinking_open=is_open,
                )
            if cache is not None and state is not None:
                self.seen = _Seen(cache.chat_id, images, prompt + "".join(said), state)
        except Stopped:
            pass
        finally:
            close = getattr(gen, "close", None)
            if close:
                close()

    def _after_seen(self, prompt: str, images: list[str], cache: CacheUse, held: _Seen) -> tuple[str, _Seen | None]:
        """The prompt that goes on from `held`, or the given one if that does not fit. As in text mode, the thinking of the
        last answer stays in it: only what mlx-vlm has already read can be left out."""
        if (cache.key is None or held.key != cache.key or cache.append_user is None or held.images != images
                or self.model_dir.name.startswith("hf-")):
            return prompt, None
        question = IM_END + append_suffix(self.as_text(cache.append_user), cache.thinking, closed=True)
        return (held.text + question, held) if prompt.endswith(question) else (prompt, None)

    def stream(
        self,
        prompt: str,
        max_tokens: int,
        *,
        sampling: dict[str, float] | None = None,
        cache: CacheUse | None = None,
        images: list[str] | None = None,
        stop: threading.Event | None = None,
        thinking_budget: int | None = None,
        tool_names: Sequence[str] = (),
        in_thinking: bool = False,
        on_read: Callable[[int, int], None] | None = None,
    ) -> Iterator[Chunk]:
        """With `stop`, reading the prompt ends between two parts and nothing is yielded. `on_read` hears how far the
        reading is (not in image mode)."""
        from mlx_lm import stream_generate
        from mlx_lm.sample_utils import make_logits_processors, make_sampler

        if self.model is None:
            raise RuntimeError(msg("llm.not_loaded"))
        cfg = sampling or sampling_for(DEFAULT_PROFILE, False)
        limit = self._thinking_budget(thinking_budget, tool_names)
        first = self._thinking_first(in_thinking)
        if self.mode == "vision":
            yield from self._stream_vision(prompt, max_tokens, cfg, images, limit, first, cache, stop)
            return
        if images:
            raise RuntimeError(msg("llm.images_need_vision"))
        sampler = make_sampler(temp=cfg["temp"], top_p=cfg["top_p"], top_k=int(cfg["top_k"]))
        processors = None
        if cfg.get("presence_penalty"):
            processors = make_logits_processors(
                presence_penalty=cfg["presence_penalty"], presence_context_size=PRESENCE_CONTEXT
            )

        def progress(done: int, total: int) -> None:
            if stop is not None and stop.is_set():
                raise Stopped
            if on_read is not None:
                on_read(done, total)

        extra: dict[str, Any] = {"prompt_progress_callback": progress}
        session: _Session | None = None
        read = 0
        shared = cache is not None and cache.prefix

        def drop() -> None:
            if shared:
                self.shared.drop()
            else:
                self.session = None

        if cache is not None:
            try:
                session, ids, read = (self.shared.open(prompt, progress) if shared
                                      else self._open_session(prompt, cache, progress))
            except BaseException as exc:
                if not (isinstance(exc, ContextFull) or shared and isinstance(exc, Stopped)):
                    drop()  # read in part: nobody knows what the cache holds
                if isinstance(exc, Stopped):
                    return
                raise
            extra["prompt_cache"] = session.cache
            if processors:
                processors = [_penalty_with_context(p, session.tokens[-PRESENCE_CONTEXT:]) for p in processors]
        else:
            ids = self._encode(prompt)
        if first is not None or limit is not None:
            # `limit` last, so nothing changes the closing text any more
            processors = [*(processors or []), *(p for p in (first, limit) if p is not None)]
        base = len(session.tokens) if session is not None else 0
        max_tokens = min(max_tokens, self.room(base + len(ids)))
        seen: list[int] = []
        end = self._thinking_end()
        is_open = end is not None
        gen = stream_generate(
            self.model,
            self.tokenizer,
            ids,
            max_tokens=max_tokens,
            sampler=sampler,
            logits_processors=processors,
            **extra,
        )
        try:
            for r in gen:
                if r.token is not None:
                    seen.append(int(r.token))
                    is_open = is_open and seen[-1] != end
                yield Chunk(
                    text=r.text,
                    tokens=r.generation_tokens,
                    tps=r.generation_tps,
                    prompt_tokens=read + r.prompt_tokens,
                    finish_reason=r.finish_reason,
                    context_tokens=base + len(ids) + len(seen),
                    thinking_cut=limit is not None and limit.cut(seen),
                    thinking_open=is_open,
                )
        except Stopped:
            # While reading, before the first token: the cache holds a part of the question
            if shared:
                self.shared.stopped(session)
            elif session is not None:
                if session.mark is not None:
                    self._rewind(session, session.mark)
                else:
                    self.session = None
        except Exception:
            drop()  # nobody knows what the cache holds
            raise
        finally:
            gen.close()
            if session is not None and seen:
                # The cache now holds the prompt + every emitted token
                session.tokens.extend(ids)
                session.tokens.extend(seen)


def _template_message(m: dict[str, Any]) -> dict[str, Any]:
    """Message for the chat template: role, content and (answer) tool calls."""
    out: dict[str, Any] = {"role": m["role"], "content": m["content"]}
    if m["role"] == "assistant":
        # `reasoning_content`: an agent sends its thinking back between two tool calls (local API)
        out.update({k: m[k] for k in ("tool_calls", "reasoning_content") if m.get(k)})
    return out


def vision_capable(model_dir: Path) -> bool:
    """Image encoder in config.json and mlx-vlm installed (without loading anything)."""
    import importlib.util
    import json

    try:
        config = json.loads((Path(model_dir) / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(config, dict) or not isinstance(config.get("vision_config"), dict):
        return False
    try:
        return importlib.util.find_spec("mlx_vlm") is not None
    except (ImportError, ValueError):
        return False


def vision_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Messages for mlx-vlm: the person's messages with images get content lists.

    `images` of a message are file paths; they go to `stream_generate` in the same order
    as `image=[...]` (see `flat_images`).
    """
    out: list[dict[str, Any]] = []
    total = 0
    for m in messages:
        n = len(m.get("images") or []) if m.get("role") == "user" else 0
        item = _template_message(m)
        if n:
            item["content"] = [{"type": "image"} for _ in range(n)] + [{"type": "text", "text": m["content"]}]
            total += n
        out.append(item)
    return out, total


def flat_images(messages: list[dict[str, Any]]) -> list[str]:
    return [str(p) for m in messages if m.get("role") == "user" for p in (m.get("images") or [])]


class ThinkParser:
    """Separates `<think>...</think>` from the answer text, also across chunk boundaries.

    Thinking comes before the answer. Once there is more of it than white space, both marks are text: an answer may
    explain them, and a file may hold them.

    A model that thinks about `</think>` also spells it out. That ends nothing if it stands in quotes, or if the backend
    knows that the token for the end is still to come (`spelled`). At the start of a line it ends the thinking all the
    same: a model may have been taught to write its end in letters. In the thinking it stays in the changed form
    (`visible_text.Marks`), so that the only `</think>` in front of an answer is the end."""

    OPEN = "<think>"
    CLOSE = "</think>"
    SPELLED = "‹/think>"
    QUOTES = frozenset("`'\"“”„‚‘’«»")

    def __init__(self, thinking: bool = False, lstrip: bool = True) -> None:
        self.thinking = thinking
        self._answered = not thinking and not lstrip
        self._buf = ""
        # drop leading line breaks at the start of a section (not on "Continue" mid-text)
        self._lstrip = lstrip
        self._line = ""  # the end of the line written last

    @property
    def kind(self) -> str:
        return "thinking" if self.thinking else "token"

    def _emit(self, out: list[tuple[str, str]], text: str) -> None:
        if self._lstrip:
            text = text.lstrip("\n")
            if not text:
                return
            self._lstrip = False
        self._answered = self._answered or not self.thinking and bool(text.strip())
        self._line = (self._line + text).rpartition("\n")[2][-200:]
        if out and out[-1][0] == self.kind:
            out[-1] = (self.kind, out[-1][1] + text)
        else:
            out.append((self.kind, text))

    def _is_text(self, idx: int, spelled: bool) -> bool | None:
        """Is the end mark at `idx` a part of the thinking? None: the next character decides."""
        line = (self._line + self._buf[:idx]).rpartition("\n")[2]
        if spelled:
            return bool(line.strip())
        if line[-1:] not in self.QUOTES:
            return False
        behind = self._buf[idx + len(self.CLOSE):][:1]
        return behind in self.QUOTES if behind else None

    def feed(self, text: str, spelled: bool = False) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        self._buf += text
        while True:
            tag = self.CLOSE if self.thinking else self.OPEN
            idx = self._buf.find(tag)
            if self._answered or not self.thinking and self._buf[:max(idx, 0)].strip():
                ready, self._buf = self._buf, ""
                if ready:
                    self._emit(out, ready)
                return out
            if idx != -1:
                is_text = self._is_text(idx, spelled) if self.thinking else False
                if is_text is None:
                    return out
                if is_text:
                    self._emit(out, self._buf[:idx] + self.SPELLED)
                    self._buf = self._buf[idx + len(tag) :]
                    continue
                if idx:
                    self._emit(out, self._buf[:idx])
                self._buf = self._buf[idx + len(tag) :]
                self.thinking = not self.thinking
                self._lstrip = True
                continue
            keep = 0
            for n in range(min(len(tag) - 1, len(self._buf)), 0, -1):
                if tag.startswith(self._buf[-n:]):
                    keep = n
                    break
            ready = self._buf[: len(self._buf) - keep]
            self._buf = self._buf[len(self._buf) - keep :]
            if ready:
                self._emit(out, ready)
            return out

    def flush(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        rest, self._buf = self._buf, ""
        if self.thinking and rest.endswith(self.CLOSE):  # nothing came behind it
            rest = rest.removesuffix(self.CLOSE)
        if rest:
            self._emit(out, rest)
        return out


def starts_in_thinking(prompt: str) -> bool:
    tail = prompt.rstrip()
    return tail.endswith(ThinkParser.OPEN)


class LLMBusy(Exception):
    """Model is loading, answering or reserved for an answer: do not unload now."""

    def __init__(self) -> None:
        detail = msg("llm.busy")
        super().__init__(detail)
        self.detail = detail


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class LLMService:
    """State of the chat model: unloaded | loading | ready | generating.

    Idle: if the model is `ready` and nobody holds it (`in_use`), a timer runs for
    `idle_minutes`. Then it is unloaded, but only if the workbench is free at that
    moment (it is taken without waiting and released only after unloading). So no chat
    can get caught between loading and its first token.

    The same for every backend; `set_backend` swaps the backend (model manager).
    """

    def __init__(
        self,
        backend: LLMBackend,
        on_change: Callable[[], None] | None = None,
        *,
        idle_minutes: float = 0.0,
        workbench: Workbench | None = None,
    ) -> None:
        self.resources = None
        self.backend = backend
        self.state = "unloaded"
        self.on_output: Callable[[str], None] | None = None
        self._on_change = on_change
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-mlx")
        self.workbench = workbench
        self.idle_minutes = clamp_idle_minutes(idle_minutes)
        # "leerlauf" (idle) | "manuell" (button) | "bild" (image job) | "absturz" (backend
        # process died) | "wechsel" (model switched) | None (never unloaded in this run).
        # Stable data values, the UI translates them.
        self.last_unload_reason: str | None = None
        self.unload_at: datetime | None = None
        self._holds = 0
        self._unloads = 0  # unloads running or triggered
        self._timer: asyncio.TimerHandle | None = None
        self._idle_since = 0.0  # loop time of the end of the last use, set with the timer
        self._auto_task: asyncio.Task | None = None
        self._unload_lock = asyncio.Lock()
        self._closed = False
        self._warm: tuple[MlxBackend, tuple] | None = None
        self._expiry: asyncio.TimerHandle | None = None
        # Another model, borrowed for single answers (a workflow step with its own model): id and
        # backend. `backend` stays the model the person chose, so no answer, setting or restart
        # can mistake the borrowed one for it.
        self._guest: tuple[str, LLMBackend] | None = None
        self._preloaded = False  # loaded by `preload`, and nobody has asked it anything yet
        self._prefix_timer: asyncio.TimerHandle | None = None  # frees the conversation of the local API
        self._ahead: tuple[str, threading.Event] | None = None  # `read_ahead` runs: chat and its stop flag

    def _notify(self) -> None:
        if self._on_change:
            self._on_change()

    def _set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            if state == "unloaded":
                self._preloaded = False
            self._reschedule()
            self._notify()

    # ---- Backend ------------------------------------------------------------
    @property
    def backend_id(self) -> str:
        """"mlx" | "llamacpp" | another id; "custom" for backends without one (tests)."""
        return str(getattr(self.backend, "backend_id", None) or "custom")

    @property
    def model_name(self) -> str | None:
        """Display name of the active model, None: the default (config.MODEL_NAME)."""
        return getattr(self.backend, "display_name", None)

    @property
    def live_name(self) -> str | None:
        """Display name of the model that loads and answers now: a borrowed one, else the active one."""
        return getattr(self._live, "display_name", None)

    @property
    def context_limit(self) -> int:
        """Context of one chat in tokens: the backend's `ctx_size` (llama.cpp) if smaller,
        never more than CONTEXT_LIMIT (MLX has no fixed size; Studio caps it there)."""
        try:
            size = int(getattr(self.backend, "ctx_size", 0) or 0)
        except (TypeError, ValueError):
            size = 0
        # Never lower because of the battery or free memory: next to a loaded 20 GB model a 32 GB
        # Mac always has little memory free, and an open chat would suddenly count as full.
        # The interface says when memory is short (LongChatNote), it does not block the chat.
        return min(size, CONTEXT_LIMIT) if size > 0 else CONTEXT_LIMIT

    @property
    def guest_id(self) -> str | None:
        """Id of the borrowed model, None: the chosen model answers."""
        return self._guest[0] if self._guest else None

    @property
    def _live(self) -> LLMBackend:
        """The backend that loads and answers now: the borrowed one, else the chosen one."""
        return self._guest[1] if self._guest else self.backend

    async def borrow(self, guest: tuple[str, Callable[[], LLMBackend]] | None) -> None:
        """Put the model for the next answer in place. Only the holder of the workbench calls this.

        `guest`: id and factory of another model; None: the chosen one. A borrowed model stays
        for the next step that wants it and goes with any unloading, at the latest after
        GUEST_SECONDS without work.
        """
        if (guest[0] if guest else None) == self.guest_id:
            return
        await self.unload("wechsel")
        if guest:
            self._guest = (guest[0], await asyncio.to_thread(guest[1]))

    async def _return_guest(self) -> None:
        guest, self._guest = self._guest, None
        close = getattr(guest[1], "close", None) if guest else None
        if close is not None:
            try:
                await self._run(close)
            except Exception:  # noqa: BLE001
                log.exception("Closing the borrowed chat backend failed")

    def pids(self) -> list[int]:
        """Child processes of the backend (llama-server), e.g. for the network self-test."""
        fn = getattr(self._live, "pids", None)
        try:
            return [int(p) for p in fn()] if fn is not None else []
        except Exception:  # noqa: BLE001
            return []

    @staticmethod
    def _stamp(model):
        if not isinstance(model, MlxBackend):
            return None
        try:
            root = model.model_dir
            if root.is_symlink():
                return None
            parts = []
            for part in root.iterdir():
                if part.is_symlink():
                    return None
                if part.is_file():
                    st = part.stat()
                    parts.append((part.name, st.st_ino, st.st_mtime_ns, st.st_size))
            if parts and sum(p[-1] for p in parts) <= 6*1024**3:
                return (root.resolve(), tuple(sorted(parts)))
        except OSError:
            pass
        return None

    def _can_keep(self):
        return (self.resources is not None and not self.resources.on_battery
                and self.resources.memory.get("pressure") not in ("kritisch", "erhoeht")
                and (self.resources.memory.get("available") or 0) >= 14*1024**3)

    @property
    def parked(self) -> bool:
        """A second small model is still in memory after a switch (state is about the active one)."""
        return self._warm is not None

    def expire_warm(self) -> Future | None:
        """Free the parked model. Returns the running unload, None: nothing was parked."""
        if self._expiry:
            self._expiry.cancel()
            self._expiry = None
        if self._warm is None:
            return None
        worker, _ = self._warm
        self._warm = None
        return self._executor.submit(worker.unload)

    async def set_backend(self, backend: LLMBackend) -> None:
        """Use another backend/model (model manager). Unloads the current one first.

        Raises LLMBusy while the model loads or answers. The workbench is taken without
        waiting so an image job or another unload is not interrupted.
        """
        if backend is self.backend:
            return
        if self.busy or self.unloading:
            raise LLMBusy()
        # A question sent meanwhile waits here instead of meeting a model that is just leaving
        holder = Holder(kind="text", label=msg("llm.unloading"))
        held = self.workbench is not None and self.workbench.try_acquire(holder)
        try:
            await self._swap(backend)
        finally:
            if held:
                self.workbench.release()

    async def _swap(self, backend: LLMBackend) -> None:
        if self._guest:
            await self.unload("wechsel")
        stamp = self._stamp(backend) if self._can_keep() else None
        prior = self._stamp(self.backend) if stamp and self.state == "ready" and self.mode == "text" else None
        if prior and stamp == prior:
            return
        hit = self._warm and self._warm[1] == stamp
        if hit:
            backend = self._warm[0]
            self._warm = None
        self.expire_warm()
        if prior:
            # Drop all user prompt state before parking a second, small MLX model.
            self.backend.drop_cache()
            self._warm = (self.backend, prior)
            self._expiry = asyncio.get_running_loop().call_later(90, self.expire_warm)
            self._set("unloaded")
        elif self.state != "unloaded":
            await self.unload("wechsel")
        old = self.backend
        self.backend = backend
        if hit:
            self._set("ready")
        close = getattr(old, "close", None)
        if close is not None:
            try:
                await self._run(close)
            except Exception:  # noqa: BLE001
                log.exception("Closing the previous chat backend failed")
        self._notify()

    def _check_alive(self) -> None:
        """A backend process that died while loaded (crash, killed): back to unloaded."""
        if self.state != "ready" or self._unloads:
            return
        fn = getattr(self._live, "alive", None)
        if fn is None:
            return
        try:
            alive = bool(fn())
        except Exception:  # noqa: BLE001
            return
        if not alive:
            log.warning("Chat backend %s stopped unexpectedly; it reloads on the next message", self.backend_id)
            self.last_unload_reason = "absturz"
            self._set("unloaded")

    # ---- Use and idle ------------------------------------------------------
    @property
    def busy(self) -> bool:
        """Loading, answering or held for work right now (chat, prompt helper ...)."""
        return self.state in ("loading", "generating") or self._holds > 0

    @contextmanager
    def in_use(self) -> Iterator[None]:
        """Hold the model for work: no idle unloading, no manual unloading."""
        self._holds += 1
        if self._reschedule():
            self._notify()
        try:
            yield
        finally:
            self._holds -= 1
            if self._reschedule():
                self._notify()

    @property
    def unloading(self) -> bool:
        return self._unloads > 0

    def _idle_due(self) -> bool:
        return ((self.idle_minutes > 0 or self._guest is not None or self._preloaded) and self.state == "ready"
                and not self.busy and self._unloads == 0)

    def _cancel_timer(self) -> bool:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self.unload_at is None:
            return False
        self.unload_at = None
        return True

    def _reschedule(self) -> bool:
        """Adjust the idle timer to the state. True if `unload_at` changed."""
        if self._closed or not self._idle_due():
            return self._cancel_timer()
        if self._timer is not None:
            return False  # timer already runs since the end of the last use
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        self._idle_since = loop.time()
        return self._arm(loop, self._idle_seconds())

    def _idle_seconds(self) -> float:
        seconds = GUEST_SECONDS if self._guest else self.idle_minutes * 60
        if self._preloaded:
            seconds = min(seconds or PRELOAD_SECONDS, PRELOAD_SECONDS)
        if self.resources is not None:
            if self.resources.on_battery:
                seconds = min(seconds, 180)
            if self.resources.memory.get("pressure") == "kritisch":
                seconds = min(seconds, 30)
        return seconds

    def resources_changed(self) -> None:
        """Now on battery, or memory became critical: a pause that already runs gets shorter, never longer."""
        if self._prefix_timer is not None and self.resources.memory.get("pressure") == "kritisch":
            self.drop_prefix()
        if self._timer is None or not self._idle_due():
            return
        loop = asyncio.get_running_loop()
        end = max(loop.time(), self._idle_since + self._idle_seconds())
        if end < self._timer.when() - 1:
            self._cancel_timer()
            self._arm(loop, end - loop.time())
            self._notify()

    def _arm(self, loop: asyncio.AbstractEventLoop, seconds: float) -> bool:
        # Time first: if the math fails, no armed timer is left behind
        unload_at = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        self._timer = loop.call_later(seconds, self._fire)
        self.unload_at = unload_at
        return True

    def set_idle_minutes(self, minutes: float) -> None:
        """Change the idle time (settings). A running timer restarts with the new value."""
        minutes = clamp_idle_minutes(minutes)
        if minutes == self.idle_minutes:
            return
        self.idle_minutes = minutes
        changed = self._cancel_timer()
        if self._reschedule() or changed:
            self._notify()

    def _fire(self) -> None:
        """Idle timer expired. Runs synchronously in the event loop: checking and taking
        the workbench happen without interruption; a chat starting at the same time either
        comes first (then no unloading) or waits for the workbench and loads again after."""
        if self._timer is not None:
            self._timer.cancel()  # harmless if this is the timer's own call
            self._timer = None
        self.unload_at = None
        if self._closed:
            return
        acquired = False
        if self._idle_due():
            holder = Holder(kind="text", label=msg("llm.unloading"))
            acquired = self.workbench is None or self.workbench.try_acquire(holder)
        if not acquired:
            # In use or workbench taken (e.g. an image job, which unloads anyway)
            self._reschedule()
            self._notify()
            return
        self._unloads += 1
        self._notify()
        self._auto_task = asyncio.ensure_future(self._auto_unload(self.workbench is not None))

    async def _auto_unload(self, holds_workbench: bool) -> None:
        try:
            await self._unload_holding("leerlauf", holds_workbench)
        except Exception:  # noqa: BLE001 - model stays loaded, timer restarts
            log.exception("Chat model could not be unloaded after idle time")
        finally:
            self._unloads -= 1
            if self._reschedule():
                self._notify()

    async def _unload_holding(self, reason: str, holds_workbench: bool) -> bool:
        try:
            return await self.unload(reason)
        finally:
            if holds_workbench and self.workbench is not None:
                self.workbench.release()

    async def unload_now(self) -> bool:
        """Unload by hand (button). False if already unloaded. LLMBusy while it works."""
        if self.state == "unloaded":
            return await self.unload()
        if self.busy:
            raise LLMBusy()
        acquired = True
        if self.workbench is not None:
            acquired = self.workbench.try_acquire(Holder(kind="text", label=msg("llm.unloading")))
            if not acquired:
                holder = self.workbench.holder
                if holder is not None and holder.kind == "text" and holder.label not in i18n.all_langs("llm.unloading"):
                    raise LLMBusy()
                # Image job (unloads itself) or another unload: unload() queues up
        # Own task: if the request is cancelled, unloading still finishes and releases
        task = asyncio.ensure_future(self._unload_holding("manuell", acquired and self.workbench is not None))
        return await asyncio.shield(task)

    def status(self) -> dict[str, Any]:
        minutes = self.idle_minutes
        return {
            "state": self.state,
            "idle_unload_minutes": int(minutes) if float(minutes).is_integer() else minutes,
            "unload_at": _iso(self.unload_at),
            "last_unload_reason": self.last_unload_reason,
        }

    @property
    def loaded(self) -> bool:
        self._check_alive()
        return self.state in ("ready", "generating")

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._executor, fn, *args)

    @property
    def vision(self) -> bool:
        """Can the model look at images (image encoder present, mlx-vlm or mmproj available)?"""
        fn = getattr(self.backend, "vision_available", None)
        try:
            return bool(fn()) if fn is not None else False
        except Exception:  # noqa: BLE001
            return False

    @property
    def vision_tools(self) -> bool:
        """Can the chat model use tools while it looks at images?"""
        return bool(getattr(self.backend, "vision_tools", False))

    @property
    def tools(self) -> bool:
        """Can the chat model use tools at all? One that exists only in image mode has none there, in no chat."""
        try:
            return self.vision_tools or not getattr(self.backend, "vision_only", False)
        except Exception:  # noqa: BLE001 - a model that cannot be read says so when it is loaded
            return True

    @property
    def mode(self) -> str | None:
        """"text" or "vision" while loaded; otherwise None."""
        if not self.loaded:
            return None
        return getattr(self._live, "mode", None) or "text"

    @property
    def text_reload(self) -> bool:
        """Loaded in image mode, and a reload would bring the text mode with its prompt cache.

        False for models that only exist in image mode: reloading them changes nothing.
        """
        return (self.mode == "vision" and not getattr(self._live, "images_in_text_mode", False)
                and not getattr(self._live, "vision_only", False))

    def fits(self, vision: bool = False, text: bool = False) -> bool:
        """Loaded, and in the mode that `ensure_loaded` with the same arguments would load."""
        unified = bool(getattr(self._live, "images_in_text_mode", False))
        return (self.loaded and (not vision or self.mode == "vision" or unified)
                and not (text and not vision and self.text_reload))

    async def preload(self, vision: bool = False, text: bool = False) -> None:
        """Load before a question comes. If none comes, the model goes again after PRELOAD_SECONDS."""
        fresh = self.state == "unloaded"
        if await self.ensure_loaded(vision=vision, text=text) and fresh:
            self._preloaded = True

    async def drop_preloaded(self) -> bool:
        """Free the memory of a preloaded model nobody has asked anything yet. True if it is gone."""
        if not self._preloaded or not self._idle_due():
            return False
        self._fire()
        if self._unloads and self._auto_task is not None:
            await asyncio.shield(self._auto_task)
        return self.state == "unloaded"

    async def ensure_loaded(self, vision: bool = False, text: bool = False) -> bool:
        """Load the model if needed (with `vision` in image mode). True if it was loaded.

        `text`: if Qwen is in image mode, reload it on mlx-lm (with prompt cache).
        Backends with `images_in_text_mode` (llama.cpp with an mmproj file) answer images
        without reloading.
        """
        if self._warm and (vision or not self._can_keep()):
            self.expire_warm()
        if self.fits(vision, text):
            return False
        switch_to_text = text and not vision and self.text_reload
        self._set("loading")
        try:
            from . import enterprise
            if enterprise.managed():
                await asyncio.to_thread(enterprise.verify_chat,self._live)
            if switch_to_text:
                # never two versions of Qwen in memory: drop the mlx-vlm one first
                await self._run(self._live.unload)
                await self._run(self._live.load)
            elif vision:
                await self._run(lambda: self._live.load(vision=True))
            else:
                await self._run(self._live.load)
        except BaseException:
            self._set("unloaded")
            raise
        self._set("ready")
        return True

    async def unload(self, reason: str | None = None) -> bool:
        """Unload. Concurrent calls run one after the other; the second does nothing."""
        self._unloads += 1
        if self._ahead is not None:
            self._ahead[1].set()
        if self._reschedule():
            self._notify()
        try:
            async with self._unload_lock:
                parked = self.expire_warm()
                if parked is not None:
                    # Whoever unloads needs the memory now, so wait until the parked model is gone
                    await asyncio.wrap_future(parked)
                if self.state == "unloaded":
                    await self._return_guest()
                    return parked is not None
                await self._run(self._live.unload)
                await self._return_guest()
                self.last_unload_reason = reason
                self._set("unloaded")
                return True
        finally:
            self._unloads -= 1
            if self._reschedule():
                self._notify()

    async def commit_cache(self, chat_id: str, key: str) -> bool:
        """Confirm the prompt cache after a saved answer (in the worker thread)."""
        fn = getattr(self._live, "commit_cache", None)
        if fn is None or not self.loaded:
            return False
        try:
            return bool(await self._run(fn, chat_id, key))
        except Exception:  # noqa: BLE001 - the cache is optional
            log.exception("Prompt cache could not be confirmed")
            return False

    def forget(self, chat_id: str) -> None:
        """Drop what the model keeps of a deleted chat. Does not wait for a running load or answer."""
        def work() -> None:
            fn = getattr(self._live, "forget", None)
            if fn is None:
                return
            try:
                fn(chat_id)
            except Exception:  # noqa: BLE001 - it also goes with the next chat or the next unloading
                log.exception("Prompt cache of a deleted chat could not be dropped")

        if self._ahead is not None and self._ahead[0] == chat_id:
            self._ahead[1].set()
        if not self._closed:
            self._executor.submit(work)

    def drop_prefix(self) -> None:
        """Free the conversation the model holds for the local API (prefix_cache.py), after a running answer."""
        if self._prefix_timer is not None:
            self._prefix_timer.cancel()
            self._prefix_timer = None
        fn = getattr(self._live, "drop_prefix", None)
        if fn is not None and self.state != "unloaded" and not self._closed:
            self._executor.submit(fn)

    @property
    def reads_ahead(self) -> bool:
        """Can `read_ahead` do anything as the model is loaded now?"""
        return self._guest is None and hasattr(self.backend, "read_ahead") and self.mode == "text"

    async def read_ahead(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, cache: CacheUse,
        stop: threading.Event, *, limit: int, first: bool,
    ) -> None:
        """Read what comes before the next question (`MlxBackend.read_ahead`), until `stop` is set.

        It is no use of the model: the idle time goes on, and an unload only sets `stop`."""
        self._ahead = (cache.chat_id, stop)
        try:
            await self._run(self.backend.read_ahead, messages, tools, cache, stop, limit, first)
        except asyncio.CancelledError:
            stop.set()
            raise
        finally:
            self._ahead = None

    async def generate(
        self,
        messages: list[dict[str, str]],
        thinking: bool,
        stop: threading.Event,
        max_tokens: int | None = None,
        *,
        profile: str | None = None,
        cache: CacheUse | None = None,
        prefix: str = "",
        prefix_thinking: bool = False,
        images: list[str] | None = None,
        tools: list[dict[str, Any]] | None = None,
        level: str | None = None,
        on_prompt: Callable[[str], str] | None = None,
        tool_filter: Any = None,
    ) -> AsyncIterator[tuple[str, Any]]:
        """Yields ("thinking", text), ("token", text) and finally ("stats", dict). While a long prompt is read,
        ("reading", {"done", "total"}) in tokens, at most once a second.

        `prefix`: text appended to the rendered prompt before Qwen continues writing
        ("Continue" after a cut-off answer). There is no prompt cache then.
        `level`: how long the model may think; without it `thinking` means full.
        `on_prompt`: sees the prompt behind the chat template; it may refuse it or add the start of the answer.
        `tool_filter` keeps tool calls out of the text (`chat_tool.ToolCallFilter`, `api_tools.ToolFilter`); a "token"
        is then empty while it holds text back.

        Marks of the chat template in the messages reach the model changed (`visible_text.Marks`). The answer and the
        arguments of its calls get them back here, for everybody who asks the model. That comes last: a mark that the
        model copied from somebody's text must not begin a thinking or a call. The thinking keeps the changed ones,
        because `</think>` is where whoever joins it with the answer looks for its end.
        """
        loop = asyncio.get_running_loop()
        started = time.monotonic()
        self._preloaded = False
        backend = self._live
        level = level or ("full" if thinking else "off")
        limit = max_tokens if max_tokens is not None else max_tokens_for(level)
        extra: dict[str, Any] = {"tools": tools} if tools and (not images or getattr(backend, "vision_tools", False)) else {}
        if getattr(backend, "render_stops", False):
            extra["stop"] = stop

        def render() -> tuple[str, Changed]:
            return backend.render_prompt(messages, thinking, **extra), getattr(backend, "changed", None) or Changed()

        try:
            prompt, changed = await self._run(render)
        except asyncio.CancelledError:
            stop.set()  # nobody waits for the template any more
            raise
        except Stopped:
            yield ("stats", {"tokens": 0, "prompt_tokens": 0, "tokens_per_second": 0.0,
                             "seconds": round(time.monotonic() - started, 2), "finish_reason": "stopped",
                             "profile": profile or DEFAULT_PROFILE, "max_tokens": limit})
            return
        if on_prompt is not None:
            prompt = on_prompt(prompt)
        if prefix:
            as_text = getattr(backend, "as_text", None)
            if as_text is not None:
                # What the model wrote so far; behind a thinking stands the mark that Studio put there
                thought, end, answer = prefix.partition(ThinkParser.CLOSE) if starts_in_thinking(prompt) else ("", "", prefix)
                prefix = as_text(thought) + end + as_text(answer)
            prompt += prefix
            cache = None
        in_thinking = prefix_thinking if prefix else starts_in_thinking(prompt)
        budget: int | None = None
        unlimited = False
        if level == "short" and (in_thinking or not prefix):
            limits = getattr(backend, "limits_thinking", None)
            if in_thinking and limits is not None and await self._run(limits):
                budget = min(THINKING_BUDGET_SHORT, limit // 2)
            else:
                # It thinks as long as it wants, so it also gets the room for that
                unlimited = True
                limit = max_tokens if max_tokens is not None else max_tokens_for("full")
        parser = ThinkParser(thinking=in_thinking, lstrip=not prefix)
        back = changed.back()
        queue: asyncio.Queue = asyncio.Queue()
        opts: dict[str, Any] = {"sampling": sampling_for(profile, thinking)}
        if images:
            opts["images"] = list(images)
        if cache is not None:
            opts["cache"] = cache
            if cache.prefix:
                if self._prefix_timer is not None:
                    self._prefix_timer.cancel()
                self._prefix_timer = loop.call_later(SHARED_SECONDS, self.drop_prefix)
        if getattr(backend, "accepts_stop", False):
            # The backend watches the stop flag itself (e.g. closes its HTTP stream),
            # so Stop works even while it is still reading a long prompt
            opts["stop"] = stop
        if in_thinking and getattr(backend, "thinking_first", False):
            opts["in_thinking"] = True
        if budget is not None:
            opts["thinking_budget"] = budget
            opts["tool_names"] = names_of(tools or [])

        def put(item) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, item)

        if getattr(backend, "tells_reading", False):
            told = [0.0, time.monotonic()]

            def on_read(done: int, total: int) -> None:
                now = time.monotonic()
                # Reading can take two parts, each with a count of its own: never back
                if total >= READING_MIN_TOKENS and done / total > told[0] and now - told[1] >= READING_SECONDS:
                    told[:] = done / total, now
                    put(("reading", {"done": done, "total": total}))

            opts["on_read"] = on_read

        def open_stream():
            try:
                return backend.stream(prompt, limit, **opts)
            except TypeError:
                if images:
                    raise
                # Older backends (tests) know neither answer style nor cache
                return backend.stream(prompt, limit)

        def work() -> None:
            last: Chunk | None = None
            try:
                gen = open_stream()
                try:
                    for chunk in gen:
                        last = chunk
                        put(("chunk", chunk))
                        if stop.is_set():
                            break
                finally:
                    close = getattr(gen, "close", None)
                    if close:
                        close()
            except BaseException as exc:  # noqa: BLE001 - hand over to the stream
                # A tokenizer written in Rust can fail with a PanicException, which is no Exception: nobody would report it
                put(("error", exc if isinstance(exc, Exception) else RuntimeError(type(exc).__name__)))
            finally:
                put(("end", last))

        self._set("generating")
        fut = loop.run_in_executor(self._executor, work)
        last: Chunk | None = None
        # Thinking time (first thinking chunk to first answer token), so "Reasoning · 12 s"
        # is still right after reloading a chat.
        think_start: float | None = None
        think_end: float | None = None

        def track(ev: tuple[str, Any]) -> tuple[str, Any]:
            nonlocal think_start, think_end
            if ev[0] == "thinking" and think_start is None:
                think_start = time.monotonic()
            elif ev[0] == "token" and think_start is not None and think_end is None:
                think_end = time.monotonic()
            return ev

        def shown(kind: str, text: str) -> tuple[str, str]:
            if kind == "token":
                text = back.feed(text if tool_filter is None else tool_filter.feed(text))
            return kind, text

        first_at: float | None = None  # first token (for diagnostics: time to first token)
        try:
            while True:
                kind, item = await queue.get()
                if kind == "reading":
                    yield "reading", item
                elif kind == "chunk":
                    if first_at is None:
                        first_at = time.monotonic()
                    last = item
                    if stop.is_set():
                        continue  # after Stop emit nothing more, only wait for the thread to end
                    for ev in parser.feed(item.text, item.thinking_open):
                        yield shown(*track(ev))
                elif kind == "error":
                    raise item
                else:
                    break
            for ev in parser.flush():
                yield shown(*track(ev))
            rest = back.feed(tool_filter.flush() if tool_filter is not None else "") + back.flush()
            if rest:
                yield "token", rest
            if tool_filter is not None:
                tool_filter.raw = Written.of(tool_filter.raw, back)
            seconds = time.monotonic() - started
            finish = "stopped" if stop.is_set() else ((last.finish_reason if last else None) or "stop")
            if self.on_output and last and last.tokens > 0 and not stop.is_set():
                self.on_output("chat")
            context = None
            if last is not None:
                context = last.context_tokens if last.context_tokens is not None else last.prompt_tokens + last.tokens
            yield (
                "stats",
                {
                    "tokens": last.tokens if last else 0,
                    "prompt_tokens": last.prompt_tokens if last else 0,
                    "tokens_per_second": round(last.tps, 1) if last else 0.0,
                    "seconds": round(seconds, 2),
                    "finish_reason": finish,
                    "profile": profile or DEFAULT_PROFILE,
                    "max_tokens": limit,
                    **({"context_tokens": context} if context else {}),
                    **({"first_token_seconds": round(first_at - started, 2)} if first_at is not None else {}),
                    **(
                        {"thinking_seconds": round((think_end or time.monotonic()) - think_start, 1)}
                        if think_start is not None
                        else {}
                    ),
                    **({"thinking_cut": True} if last is not None and last.thinking_cut else {}),
                    **({"thinking_unlimited": True} if unlimited else {}),
                },
            )
        finally:
            stop.set()
            try:
                await asyncio.shield(fut)
            except asyncio.CancelledError:
                raise
            except BaseException:  # noqa: BLE001
                pass
            if self.state == "generating":
                self._set("ready")

    def shutdown(self) -> None:
        self._closed = True
        self._cancel_timer()
        if self._prefix_timer is not None:
            self._prefix_timer.cancel()
        if self._auto_task is not None and not self._auto_task.done():
            self._auto_task.cancel()
        self.expire_warm()
        self._executor.shutdown(wait=False, cancel_futures=True)
        # Backends with a child process (llama-server) must not outlive the server
        for backend in (self.backend, self._guest[1] if self._guest else None):
            close = getattr(backend, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:  # noqa: BLE001
                    log.exception("Closing the chat backend failed")
