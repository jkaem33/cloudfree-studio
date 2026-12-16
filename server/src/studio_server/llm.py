"""Textmodell über mlx-lm: laden, entladen, streamen (in einem eigenen Thread).

Geprüft gegen mlx-lm 0.32.2 / mlx 0.32.5:
- `mlx_lm.load(path) -> (model, TokenizerWrapper)`
- `TokenizerWrapper.apply_chat_template(messages, add_generation_prompt=True,
  tokenize=False, enable_thinking=bool)`; das Qwen3.6-Template endet mit
  "<think>\\n" (Denken an) bzw. "<think>\\n\\n</think>\\n\\n" (Denken aus).
  Bei Denken an beginnt die Ausgabe also *innerhalb* des Denkblocks.
- `mlx_lm.stream_generate(model, tokenizer, prompt, max_tokens=..., sampler=...)`
  liefert `GenerationResponse(text, generation_tokens, generation_tps, ...)`.
- `mlx_lm.sample_utils.make_sampler(temp, top_p, top_k=...)`
- Speicher freigeben: `mx.clear_cache()` (mx.metal.clear_cache ist veraltet).
- `mlx_lm.sample_utils.make_logits_processors(presence_penalty=..., presence_context_size=...)`
  (Malus gegen Wiederholungsschleifen, Qwen-Empfehlung 1,5).
- Prompt-Cache (Labor 16.12.2026, Versuch k): `mlx_lm.models.cache.make_prompt_cache(model)`,
  `stream_generate(..., prompt=<Token-Liste>, prompt_cache=cache)`. Der Cache von Qwen3.6
  (30 × ArraysCache + 10 × KVCache) lässt sich nicht kürzen. Die nächste Nutzer-Nachricht wird
  deshalb als Roh-Token angehängt (`<|im_end|>` falls nötig, `\n<|im_start|>user\n…<|im_end|>\n
  <|im_start|>assistant\n` + Denk-Kopf); das Template neu zu rendern bricht das Präfix.
  Nach einer Antwort enthält der Cache Prompt + alle erzeugten Token (generate_step rechnet
  jedes ausgegebene Token schon in den Cache, bevor es ausgegeben wird).
- Bilder im Chat (Labor 16.12.2026, Versuch i): Qwen3.6 bringt einen Bild-Encoder mit
  (`vision_config`, 333 `vision_tower`-Tensoren). `mlx_vlm.load(path) -> (model, processor)`,
  `mlx_vlm.apply_chat_template(processor, model.config, messages, num_images=n,
  enable_thinking=bool)` mit Inhaltslisten `[{"type": "image"}, …, {"type": "text"}]` und
  `mlx_vlm.stream_generate(model, processor, prompt, image=[pfade], max_tokens=…,
  temperature=…, top_p=…, top_k=…)`; Streaming und Denken wie bei mlx-lm, Footprint 23,0 GB.
  Studio lädt Qwen erst dann über mlx-vlm („Bildmodus“), wenn ein Chat Bilder enthält:
  Text-Chats bleiben beim erprobten mlx-lm-Weg mit Prompt-Cache. Ist der Bildmodus geladen,
  beantwortet er auch reine Text-Nachrichten (ohne Prompt-Cache), bis Qwen entladen wird.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterator, Protocol

from .config import clamp_idle_minutes
from .workbench import Holder, Workbench

log = logging.getLogger(__name__)

# Antwortlänge: ohne Denken 8k, mit Denken 16k (Denktext und Antwort zusammen).
# Endet eine Antwort an dieser Grenze (finish_reason "length"), zeigt Studio
# „Antwort gekürzt“ mit „Weiter“.
MAX_TOKENS = 8192
MAX_TOKENS_THINKING = 16384
# Obergrenze für den Kontext eines Chats. Qwen3.6 könnte mehr, aber der Speicher für
# den Verlauf wächst mit (grob 2,6 GB bei 128k neben ~20 GB Modell).
CONTEXT_LIMIT = 65536
# So viel Arbeitsspeicher muss frei sein, bevor Studio Qwen3.6 unbeaufsichtigt im Bildmodus
# lädt (Nachtschicht-Bewertung): Footprint 23,0 GB (Labor, mlx-vlm) plus etwas Luft.
VISION_MEMORY_NEEDED_BYTES = 24 * 1024**3
# Ein Text-Qwen (mlx-lm) belegt grob so viel; er wird vor dem Bildmodus entladen.
TEXT_MEMORY_BYTES = 20 * 1024**3
# Ab diesem Anteil schlägt Studio „Zusammenfassen und neu weiter“ vor
CONTEXT_WARN = 0.75

# Antwortstil („Präzise · Normal · Kreativ“). Normal mit Denken = Qwen-Empfehlung aus
# generation_config.json (1.0/0.95/20); presence_penalty ist der Malus gegen
# Wiederholungsschleifen (Qwen empfiehlt 0–2, 1,5 für quantisierte Modelle). Er wirkt
# in mlx-lm über ein Fenster der letzten Token, nicht über die ganze Antwort.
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


def max_tokens_for(thinking: bool) -> int:
    return MAX_TOKENS_THINKING if thinking else MAX_TOKENS

BUSY_DETAIL = "Qwen ist gerade beschäftigt. Entladen geht, sobald die Antwort fertig ist."
UNLOAD_LABEL = "Qwen wird entladen."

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
    # Token im Kontext nach diesem Stück (Prompt-Cache + erzeugt); None = unbekannt
    context_tokens: int | None = None


@dataclass
class CacheUse:
    """Prompt-Cache für einen Chat.

    `key` ist der Fingerabdruck des Verlaufs *vor* der neuen Nutzer-Nachricht. Passt er zum
    gehaltenen Cache, hängt das Backend nur `append_user` als Roh-Token an (warm). Sonst
    rechnet es den ganzen Prompt neu (kalt) und hält danach den Cache dieses Chats, bis
    `commit_cache` ihn mit dem neuen Fingerabdruck bestätigt.
    """

    chat_id: str
    key: str | None = None
    append_user: str | None = None
    thinking: bool = False


class LLMBackend(Protocol):
    def load(self) -> None: ...
    def unload(self) -> None: ...
    def render_prompt(self, messages: list[dict[str, str]], enable_thinking: bool) -> str: ...
    def stream(self, prompt: str, max_tokens: int) -> Iterator[Chunk]: ...


@dataclass
class _Session:
    chat_id: str
    cache: Any
    tokens: list[int]
    key: str | None = None  # None: noch nicht bestätigt (Antwort läuft oder brach ab)


IM_END = "<|im_end|>"


def append_suffix(user_text: str, thinking: bool, closed: bool) -> str:
    """Roh-Text für die nächste Nutzer-Nachricht hinter einem gehaltenen Cache (ChatML)."""
    head = "<think>\n" if thinking else "<think>\n\n</think>\n\n"
    return (
        ("" if closed else IM_END)
        + f"\n<|im_start|>user\n{user_text}{IM_END}\n<|im_start|>assistant\n"
        + head
    )


class MlxBackend:
    """Echtes Modell. Alle Aufrufe laufen im selben Arbeits-Thread."""

    def __init__(self, model_dir: Path) -> None:
        self.model_dir = Path(model_dir)
        self.model = None
        self.tokenizer = None
        # mlx-vlm: Prozessor (Bildvorverarbeitung + Tokenizer), nur im Bildmodus
        self.processor = None
        # "text" (mlx-lm) | "vision" (mlx-vlm) | None (nicht geladen)
        self.mode: str | None = None
        # Prompt-Cache, nur für einen Chat (den zuletzt benutzten)
        self.session: _Session | None = None
        self._vision: bool | None = None

    def vision_available(self) -> bool:
        """Hat das Modell einen Bild-Encoder und ist mlx-vlm installiert? (ohne zu laden)"""
        if self._vision is None:
            self._vision = vision_capable(self.model_dir)
        return self._vision

    def _ensure_tokenizer(self) -> None:
        if self.tokenizer is None:
            from mlx_lm.utils import load_tokenizer

            self.tokenizer = load_tokenizer(self.model_dir)

    def load(self, vision: bool = False) -> None:
        if not self.model_dir.is_dir():
            raise FileNotFoundError(f"Modellordner fehlt: {self.model_dir}")
        if vision:
            if self.model is not None and self.mode == "vision":
                return
            if not self.vision_available():
                raise RuntimeError("Dieses Modell kann keine Bilder ansehen (mlx-vlm oder Bild-Encoder fehlt).")
            if self.model is not None:
                # Speicherregel: nie zwei Fassungen von Qwen gleichzeitig im Speicher
                self.unload()
            from mlx_vlm import load as vlm_load

            model, processor = vlm_load(str(self.model_dir))
            self.model = model
            self.processor = processor
            self.tokenizer = getattr(processor, "tokenizer", processor)
            self.mode = "vision"
            return
        if self.model is not None:
            return  # Text geht auch im Bildmodus
        from mlx_lm import load

        model, tokenizer = load(str(self.model_dir))
        self.model = model
        self.tokenizer = tokenizer
        self.processor = None
        self.mode = "text"

    def unload(self) -> None:
        import mlx.core as mx

        model = self.model
        if self.mode == "vision":
            # Der Tokenizer des Prozessors gehört zu mlx-vlm; für Text lädt mlx-lm seinen eigenen
            self.tokenizer = None
        self.model = None
        self.processor = None
        self.mode = None
        self.session = None
        del model
        # Die Gewichte sind ab hier freigegeben; Aufräumen ist nur noch Kür und darf den
        # Zustand nicht auf "ready" festhalten.
        try:
            gc.collect()
            mx.clear_cache()
        except Exception:  # noqa: BLE001
            log.exception("Aufräumen nach dem Entladen fehlgeschlagen")

    def render_prompt(
        self, messages: list[dict[str, Any]], enable_thinking: bool, tools: list[dict[str, Any]] | None = None
    ) -> str:
        if self.mode == "vision" and self.model is not None and self.processor is not None:
            # Im Bildmodus gibt es kein Werkzeug (der Weg über mlx-vlm ist dafür nicht geprüft)
            return self._vision_prompt(messages, enable_thinking)
        self._ensure_tokenizer()
        extra: dict[str, Any] = {"tools": tools} if tools else {}
        return self.tokenizer.apply_chat_template(
            [_template_message(m) for m in messages],
            add_generation_prompt=True,
            tokenize=False,
            enable_thinking=enable_thinking,
            **extra,
        )

    def _vision_prompt(self, messages: list[dict[str, Any]], enable_thinking: bool) -> str:
        """Chat-Template über mlx-vlm; Bilder stehen als Bildmarken vor dem Text ihrer Nachricht."""
        from mlx_vlm import apply_chat_template

        prompt, total = vision_messages(messages)
        return apply_chat_template(
            self.processor, self.model.config, prompt, num_images=total, enable_thinking=enable_thinking
        )

    def _encode(self, text: str) -> list[int]:
        return list(self.tokenizer.encode(text, add_special_tokens=False))

    def _closed(self, tokens: list[int]) -> bool:
        if not tokens:
            return True
        return self.tokenizer.decode(tokens[-1:]) == IM_END

    def commit_cache(self, chat_id: str, key: str) -> bool:
        """Cache nach einer gespeicherten Antwort mit dem neuen Verlauf verknüpfen."""
        s = self.session
        if s is None or s.chat_id != chat_id:
            return False
        s.key = key
        return True

    def drop_cache(self) -> None:
        self.session = None

    def _stream_vision(
        self, prompt: str, max_tokens: int, cfg: dict[str, float], images: list[str] | None
    ) -> Iterator[Chunk]:
        from mlx_vlm import stream_generate as vlm_stream_generate

        # Im Bildmodus kein Prompt-Cache (ein gehaltener mlx-lm-Cache passt nicht mehr)
        self.session = None
        kwargs: dict[str, Any] = {
            "max_tokens": max_tokens,
            "temperature": cfg["temp"],
            "top_p": cfg["top_p"],
            "top_k": int(cfg["top_k"]),
        }
        if cfg.get("presence_penalty"):
            kwargs["presence_penalty"] = cfg["presence_penalty"]
            kwargs["presence_context_size"] = PRESENCE_CONTEXT
        gen = vlm_stream_generate(self.model, self.processor, prompt, image=list(images or []) or None, **kwargs)
        try:
            for r in gen:
                yield Chunk(
                    text=r.text,
                    tokens=r.generation_tokens,
                    tps=r.generation_tps,
                    prompt_tokens=r.prompt_tokens,
                    finish_reason=r.finish_reason,
                    context_tokens=(r.prompt_tokens + r.generation_tokens) or None,
                )
        finally:
            close = getattr(gen, "close", None)
            if close:
                close()

    def stream(
        self,
        prompt: str,
        max_tokens: int,
        *,
        sampling: dict[str, float] | None = None,
        cache: CacheUse | None = None,
        images: list[str] | None = None,
    ) -> Iterator[Chunk]:
        from mlx_lm import stream_generate
        from mlx_lm.sample_utils import make_logits_processors, make_sampler

        if self.model is None:
            raise RuntimeError("Modell nicht geladen")
        cfg = sampling or sampling_for(DEFAULT_PROFILE, False)
        if self.mode == "vision":
            yield from self._stream_vision(prompt, max_tokens, cfg, images)
            return
        if images:
            raise RuntimeError("Für Bilder muss Qwen im Bildmodus geladen sein.")
        sampler = make_sampler(temp=cfg["temp"], top_p=cfg["top_p"], top_k=int(cfg["top_k"]))
        processors = None
        if cfg.get("presence_penalty"):
            processors = make_logits_processors(
                presence_penalty=cfg["presence_penalty"], presence_context_size=PRESENCE_CONTEXT
            )
        extra: dict[str, Any] = {}
        session = self.session
        if cache is not None:
            warm = (
                session is not None
                and session.chat_id == cache.chat_id
                and session.key is not None
                and cache.key is not None
                and session.key == cache.key
                and cache.append_user is not None
            )
            if warm:
                assert session is not None
                ids = self._encode(append_suffix(cache.append_user or "", cache.thinking, self._closed(session.tokens)))
            else:
                from mlx_lm.models.cache import make_prompt_cache

                # Kalt: alter Cache weg (auch der eines anderen Chats), neuer für diesen Chat
                self.session = None
                ids = self._encode(prompt)
                session = _Session(chat_id=cache.chat_id, cache=make_prompt_cache(self.model), tokens=[])
            session.key = None  # gilt erst wieder nach commit_cache
            self.session = session
            extra["prompt_cache"] = session.cache
            gen_prompt: Any = ids
        else:
            ids = self._encode(prompt)
            gen_prompt = ids
        base = len(session.tokens) if (cache is not None and session is not None) else 0
        seen: list[int] = []
        gen = stream_generate(
            self.model,
            self.tokenizer,
            gen_prompt,
            max_tokens=max_tokens,
            sampler=sampler,
            logits_processors=processors,
            **extra,
        )
        try:
            for r in gen:
                if r.token is not None:
                    seen.append(int(r.token))
                yield Chunk(
                    text=r.text,
                    tokens=r.generation_tokens,
                    tps=r.generation_tps,
                    prompt_tokens=r.prompt_tokens,
                    finish_reason=r.finish_reason,
                    context_tokens=base + len(ids) + len(seen),
                )
        finally:
            gen.close()
            if cache is not None and session is not None:
                # Der Cache enthält jetzt Prompt + jedes ausgegebene Token
                session.tokens.extend(ids)
                session.tokens.extend(seen)


def _template_message(m: dict[str, Any]) -> dict[str, Any]:
    """Nachricht fürs Chat-Template: Rolle, Inhalt und (Antwort) Werkzeug-Aufrufe."""
    out: dict[str, Any] = {"role": m["role"], "content": m["content"]}
    if m.get("tool_calls") and m["role"] == "assistant":
        out["tool_calls"] = m["tool_calls"]
    return out


def vision_capable(model_dir: Path) -> bool:
    """Bild-Encoder in der config.json und mlx-vlm installiert (ohne etwas zu laden)."""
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
    """Nachrichten für mlx-vlm: eigene Nachrichten mit Bildern bekommen Inhaltslisten.

    `images` einer Nachricht sind Dateipfade; sie gehen in derselben Reihenfolge als
    `image=[…]` an `stream_generate` (siehe `flat_images`).
    """
    out: list[dict[str, Any]] = []
    total = 0
    for m in messages:
        n = len(m.get("images") or []) if m.get("role") == "user" else 0
        if n:
            content: Any = [{"type": "image"} for _ in range(n)] + [{"type": "text", "text": m["content"]}]
            total += n
        else:
            content = m["content"]
        out.append({"role": m["role"], "content": content})
    return out, total


def flat_images(messages: list[dict[str, Any]]) -> list[str]:
    return [str(p) for m in messages if m.get("role") == "user" for p in (m.get("images") or [])]


class ThinkParser:
    """Trennt `<think>…</think>` vom Antworttext, auch über Chunk-Grenzen."""

    OPEN = "<think>"
    CLOSE = "</think>"

    def __init__(self, thinking: bool = False, lstrip: bool = True) -> None:
        self.thinking = thinking
        self._buf = ""
        # führende Zeilenumbrüche am Abschnittsanfang weglassen (nicht beim „Weiter“ mitten im Text)
        self._lstrip = lstrip

    @property
    def kind(self) -> str:
        return "thinking" if self.thinking else "token"

    def _emit(self, out: list[tuple[str, str]], text: str) -> None:
        if self._lstrip:
            text = text.lstrip("\n")
            if not text:
                return
            self._lstrip = False
        if out and out[-1][0] == self.kind:
            out[-1] = (self.kind, out[-1][1] + text)
        else:
            out.append((self.kind, text))

    def feed(self, text: str) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        self._buf += text
        while True:
            tag = self.CLOSE if self.thinking else self.OPEN
            idx = self._buf.find(tag)
            if idx != -1:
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
        if self._buf:
            self._emit(out, self._buf)
            self._buf = ""
        return out


def starts_in_thinking(prompt: str) -> bool:
    tail = prompt.rstrip()
    return tail.endswith(ThinkParser.OPEN)


class LLMBusy(Exception):
    """Modell lädt, antwortet oder ist für eine Antwort vorgemerkt: jetzt nicht entladen."""

    def __init__(self) -> None:
        super().__init__(BUSY_DETAIL)
        self.detail = BUSY_DETAIL


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class LLMService:
    """Zustand des Textmodells: unloaded | loading | ready | generating.

    Leerlauf: Ist das Modell `ready` und hält es niemand (`in_use`), läuft eine Uhr
    über `idle_minutes`. Danach wird es entladen, aber nur, wenn die Werkbank in
    diesem Moment frei ist (sie wird ohne Warten genommen und erst nach dem Entladen
    freigegeben). So kann kein Chat zwischen Laden und erstem Token stehen.
    """

    def __init__(
        self,
        backend: LLMBackend,
        on_change: Callable[[], None] | None = None,
        *,
        idle_minutes: float = 0.0,
        workbench: Workbench | None = None,
    ) -> None:
        self.backend = backend
        self.state = "unloaded"
        self._on_change = on_change
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-mlx")
        self.workbench = workbench
        self.idle_minutes = clamp_idle_minutes(idle_minutes)
        # "leerlauf" | "manuell" | "bild" | None (in diesem Serverlauf noch nie entladen)
        self.last_unload_reason: str | None = None
        self.unload_at: datetime | None = None
        self._holds = 0
        self._unloads = 0  # laufende oder angestoßene Entladevorgänge
        self._timer: asyncio.TimerHandle | None = None
        self._auto_task: asyncio.Task | None = None
        self._unload_lock = asyncio.Lock()
        self._closed = False

    def _notify(self) -> None:
        if self._on_change:
            self._on_change()

    def _set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self._reschedule()
            self._notify()

    # ---- Nutzung und Leerlauf ---------------------------------------------
    @property
    def busy(self) -> bool:
        """Lädt, antwortet oder wird gerade für Arbeit gehalten (Chat, Prompt-Helfer …)."""
        return self.state in ("loading", "generating") or self._holds > 0

    @contextmanager
    def in_use(self) -> Iterator[None]:
        """Modell für Arbeit halten: keine Leerlauf-Entladung, kein manuelles Entladen."""
        self._holds += 1
        if self._reschedule():
            self._notify()
        try:
            yield
        finally:
            self._holds -= 1
            if self._reschedule():
                self._notify()

    def _idle_due(self) -> bool:
        return self.idle_minutes > 0 and self.state == "ready" and not self.busy and self._unloads == 0

    def _cancel_timer(self) -> bool:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self.unload_at is None:
            return False
        self.unload_at = None
        return True

    def _reschedule(self) -> bool:
        """Leerlauf-Uhr an den Zustand anpassen. True, wenn sich `unload_at` geändert hat."""
        if self._closed or not self._idle_due():
            return self._cancel_timer()
        if self._timer is not None:
            return False  # Uhr läuft schon seit dem Ende der letzten Nutzung
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        seconds = self.idle_minutes * 60
        # Zeitpunkt zuerst: schlägt die Rechnung fehl, bleibt keine Uhr scharf zurück
        unload_at = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        self._timer = loop.call_later(seconds, self._fire)
        self.unload_at = unload_at
        return True

    def set_idle_minutes(self, minutes: float) -> None:
        """Leerlaufzeit ändern (Einstellungen). Eine laufende Uhr startet mit dem neuen Wert neu."""
        minutes = clamp_idle_minutes(minutes)
        if minutes == self.idle_minutes:
            return
        self.idle_minutes = minutes
        changed = self._cancel_timer()
        if self._reschedule() or changed:
            self._notify()

    def _fire(self) -> None:
        """Leerlauf-Uhr abgelaufen. Läuft synchron in der Event-Loop: Prüfen und
        Werkbank nehmen geschieht ohne Unterbrechung, ein gleichzeitig startender
        Chat kommt entweder vorher (dann kein Entladen) oder wartet auf die Werkbank
        und lädt danach neu."""
        if self._timer is not None:
            self._timer.cancel()  # harmlos, falls dies der Aufruf der Uhr selbst ist
            self._timer = None
        self.unload_at = None
        if self._closed:
            return
        acquired = False
        if self._idle_due():
            holder = Holder(kind="text", label=UNLOAD_LABEL)
            acquired = self.workbench is None or self.workbench.try_acquire(holder)
        if not acquired:
            # In Benutzung oder Werkbank belegt (z. B. Bildauftrag, der ohnehin entlädt)
            self._reschedule()
            self._notify()
            return
        self._unloads += 1
        self._notify()
        self._auto_task = asyncio.ensure_future(self._auto_unload(self.workbench is not None))

    async def _auto_unload(self, holds_workbench: bool) -> None:
        try:
            await self._unload_holding("leerlauf", holds_workbench)
        except Exception:  # noqa: BLE001 - Modell bleibt geladen, Uhr startet neu
            log.exception("Textmodell konnte nach Leerlauf nicht entladen werden")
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
        """Manuell entladen (Knopf). False, wenn schon entladen. LLMBusy, solange es arbeitet."""
        if self.state == "unloaded":
            return False
        if self.busy:
            raise LLMBusy()
        acquired = True
        if self.workbench is not None:
            acquired = self.workbench.try_acquire(Holder(kind="text", label=UNLOAD_LABEL))
            if not acquired:
                holder = self.workbench.holder
                if holder is not None and holder.kind == "text" and holder.label != UNLOAD_LABEL:
                    raise LLMBusy()
                # Bildauftrag (entlädt selbst) oder anderes Entladen: unload() reiht sich ein
        # Eigene Aufgabe: bricht die Anfrage ab, wird trotzdem fertig entladen und freigegeben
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
        return self.state in ("ready", "generating")

    async def _run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self._executor, fn, *args)

    @property
    def vision(self) -> bool:
        """Kann Qwen Bilder ansehen (Bild-Encoder vorhanden, mlx-vlm installiert)?"""
        fn = getattr(self.backend, "vision_available", None)
        try:
            return bool(fn()) if fn is not None else False
        except Exception:  # noqa: BLE001
            return False

    @property
    def mode(self) -> str | None:
        """"text" oder "vision", solange geladen; sonst None."""
        if not self.loaded:
            return None
        return getattr(self.backend, "mode", None) or "text"

    async def ensure_loaded(self, vision: bool = False, text: bool = False) -> bool:
        """Lädt das Modell, falls nötig (mit `vision` im Bildmodus). True, wenn geladen wurde.

        `text`: Steckt Qwen im Bildmodus, zurück auf mlx-lm (mit Prompt-Cache) umladen.
        """
        switch_to_text = text and not vision and self.loaded and self.mode == "vision"
        if self.loaded and (not vision or self.mode == "vision") and not switch_to_text:
            return False
        self._set("loading")
        try:
            if switch_to_text:
                # nie zwei Fassungen von Qwen im Speicher: erst die mlx-vlm-Fassung weg
                await self._run(self.backend.unload)
                await self._run(self.backend.load)
            elif vision:
                await self._run(lambda: self.backend.load(vision=True))
            else:
                await self._run(self.backend.load)
        except BaseException:
            self._set("unloaded")
            raise
        self._set("ready")
        return True

    async def unload(self, reason: str | None = None) -> bool:
        """Entladen. Gleichzeitige Aufrufe laufen nacheinander; der zweite tut nichts."""
        self._unloads += 1
        if self._reschedule():
            self._notify()
        try:
            async with self._unload_lock:
                if self.state == "unloaded":
                    return False
                await self._run(self.backend.unload)
                self.last_unload_reason = reason
                self._set("unloaded")
                return True
        finally:
            self._unloads -= 1
            if self._reschedule():
                self._notify()

    async def commit_cache(self, chat_id: str, key: str) -> bool:
        """Prompt-Cache nach einer gespeicherten Antwort bestätigen (im Arbeits-Thread)."""
        fn = getattr(self.backend, "commit_cache", None)
        if fn is None or not self.loaded:
            return False
        try:
            return bool(await self._run(fn, chat_id, key))
        except Exception:  # noqa: BLE001 - Cache ist Kür
            log.exception("Prompt-Cache ließ sich nicht bestätigen")
            return False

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
    ) -> AsyncIterator[tuple[str, Any]]:
        """Liefert ("thinking", text), ("token", text) und zum Schluss ("stats", dict).

        `prefix`: Text, der an den gerenderten Prompt angehängt wird, bevor Qwen weiter-
        schreibt („Weiter“ nach einer gekürzten Antwort). Dann gibt es keinen Prompt-Cache.
        """
        loop = asyncio.get_running_loop()
        started = time.monotonic()
        limit = max_tokens if max_tokens is not None else max_tokens_for(thinking)
        if tools and not images:
            # Werkzeuge (Bilder im Chat) gehen nur über das Text-Template (mlx-lm)
            prompt = await self._run(lambda: self.backend.render_prompt(messages, thinking, tools=tools))
        else:
            prompt = await self._run(self.backend.render_prompt, messages, thinking)
        if prefix:
            prompt += prefix
            cache = None
        parser = ThinkParser(thinking=prefix_thinking if prefix else starts_in_thinking(prompt), lstrip=not prefix)
        queue: asyncio.Queue = asyncio.Queue()
        opts: dict[str, Any] = {"sampling": sampling_for(profile, thinking)}
        if images:
            # Bilder: kein Prompt-Cache (mlx-vlm rechnet den ganzen Verlauf)
            cache = None
            opts["images"] = list(images)
        if cache is not None:
            opts["cache"] = cache

        def put(item) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, item)

        def open_stream():
            try:
                return self.backend.stream(prompt, limit, **opts)
            except TypeError:
                if images:
                    raise
                # Ältere Backends (Tests) kennen weder Antwortstil noch Cache
                return self.backend.stream(prompt, limit)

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
            except BaseException as exc:  # noqa: BLE001 - an den Stream weiterreichen
                put(("error", exc))
            finally:
                put(("end", last))

        self._set("generating")
        fut = loop.run_in_executor(self._executor, work)
        last: Chunk | None = None
        # Denkdauer (erstes Denk-Stück bis zum ersten Antwort-Token), damit "Gedankengang · 12 s"
        # auch nach dem Neuladen eines Chats stimmt.
        think_start: float | None = None
        think_end: float | None = None

        def track(ev: tuple[str, Any]) -> tuple[str, Any]:
            nonlocal think_start, think_end
            if ev[0] == "thinking" and think_start is None:
                think_start = time.monotonic()
            elif ev[0] == "token" and think_start is not None and think_end is None:
                think_end = time.monotonic()
            return ev

        first_at: float | None = None  # erstes Token (für die Diagnose: Zeit bis zum ersten Token)
        try:
            while True:
                kind, item = await queue.get()
                if kind == "chunk":
                    if first_at is None:
                        first_at = time.monotonic()
                    last = item
                    if stop.is_set():
                        continue  # nach Stop nichts mehr ausgeben, nur auf das Thread-Ende warten
                    for ev in parser.feed(item.text):
                        yield track(ev)
                elif kind == "error":
                    raise item
                else:
                    break
            for ev in parser.flush():
                yield track(ev)
            seconds = time.monotonic() - started
            finish = "stopped" if stop.is_set() else ((last.finish_reason if last else None) or "stop")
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
        if self._auto_task is not None and not self._auto_task.done():
            self._auto_task.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)
