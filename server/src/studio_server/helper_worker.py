"""Process for the helper model: reads JSON lines from stdin, answers on stdout.

Commands:
- `{"cmd": "load"}` → `{"ok": true}` or `{"ok": false, "error": "…"}`
- `{"cmd": "generate", "messages": [...], "max_tokens": n}` → `{"text": "…", "tokens": n}`
- `{"cmd": "generate", …, "stream": true}` → several `{"delta": "…"}`, finally
  `{"text": "…", "tokens": n, "done": true}` (with `"stopped": true` if `stop` came)
- `{"cmd": "stop"}` during a streamed run → the run ends after the next token
- `{"cmd": "quit"}` → the process ends

With `--sehen` ("see") the process loads the same model through mlx-vlm (Qwen3.5 4B comes
with an image encoder). Then own messages may carry `images: [paths]`; Studio uses that for
the image descriptions when idle (gallery search). Without images the image mode answers
like the text mode.

stdin is read unbuffered through the file descriptor (own line buffer, `PipeReader`): so a
stop line is seen even while the model writes.

Offline: the package `studio_server` sets HF_HUB_OFFLINE and friends on import; loading
only happens from the given local folder. Without thinking (enable_thinking=False).
Error texts are plain English; the server puts a translated headline in front of them.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import studio_server  # noqa: F401  - sets the offline variables before any HF import
from studio_server.platform_support import PipeReader
from studio_server.visible_text import Marks


# protocol channel: the real stdout. Everything libraries print goes to stderr (main).
_PROTO = sys.stdout
MAX_TOKENS_LIMIT = 512


def _send(data: dict) -> None:
    _PROTO.write(json.dumps(data, ensure_ascii=False) + "\n")
    _PROTO.flush()


class LineReader:
    """JSON lines from a file descriptor, without Python's read buffer."""

    def __init__(self, fd: int) -> None:
        self.pipe = PipeReader(fd, ahead=False)
        self.buf = b""
        self.eof = False

    def _take(self) -> dict[str, Any] | None:
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            try:
                data = json.loads(line.decode("utf-8"))
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
        return None

    def next(self, timeout: float | None) -> dict[str, Any] | None:
        """Next command; None on timeout (timeout=0: only peek) or end."""
        while True:
            req = self._take()
            if req is not None:
                return req
            if self.eof:
                return None
            chunk = self.pipe.read(timeout)
            if chunk is None:
                return None
            if not chunk:
                self.eof = True
                return None
            self.buf += chunk


def _vision_stream(model: Any, processor: Any, messages: list[dict[str, Any]], limit: int):
    """mlx-vlm: image markers before the text of the own message, paths as `image=[…]`."""
    from mlx_vlm import apply_chat_template
    from mlx_vlm import stream_generate as vlm_stream_generate

    from .llm import flat_images, vision_messages

    prompt_messages, total = vision_messages(Marks.of(getattr(processor, "tokenizer", processor)).messages(messages))
    prompt = apply_chat_template(processor, model.config, prompt_messages, num_images=total, enable_thinking=False)
    images = flat_images(messages)
    return vlm_stream_generate(
        model, processor, prompt, image=images or None, max_tokens=limit, temperature=0.7, top_p=0.8, top_k=20
    )


def _text_stream(model: Any, tokenizer: Any, messages: list[dict[str, Any]], limit: int):
    from mlx_lm import stream_generate
    from mlx_lm.sample_utils import make_sampler

    prompt = tokenizer.apply_chat_template(
        [{"role": m.get("role"), "content": m.get("content")} for m in Marks.of(tokenizer).messages(messages)],
        add_generation_prompt=True,
        tokenize=False,
        enable_thinking=False,
    )
    sampler = make_sampler(temp=0.7, top_p=0.8, top_k=20)
    return stream_generate(model, tokenizer, prompt, max_tokens=limit, sampler=sampler)


def _generate(model: Any, tokenizer: Any, req: dict[str, Any], reader: LineReader, vision: bool = False) -> None:
    messages = [m for m in (req.get("messages") or []) if isinstance(m, dict)]
    text = ""
    tokens = 0
    limit = max(1, min(int(req.get("max_tokens") or 48), MAX_TOKENS_LIMIT))
    streaming = bool(req.get("stream"))
    stopped = False
    if not vision and any(m.get("images") for m in messages):
        raise RuntimeError("Bilder gehen nur im Bildmodus (--sehen).")
    gen = _vision_stream(model, tokenizer, messages, limit) if vision else _text_stream(model, tokenizer, messages, limit)
    for r in gen:
        text += r.text
        tokens = r.generation_tokens
        if streaming:
            if r.text:
                _send({"delta": r.text})
            # a stop line? (without waiting)
            cmd = reader.next(0)
            if cmd is not None and cmd.get("cmd") in ("stop", "quit"):
                stopped = True
                if cmd.get("cmd") == "quit":
                    reader.eof = True
                break
    out: dict[str, Any] = {"text": text, "tokens": tokens}
    if streaming:
        out["done"] = True
        if stopped:
            out["stopped"] = True
    _send(out)


def main(argv: list[str]) -> int:
    global _PROTO
    _PROTO = sys.stdout
    if hasattr(_PROTO, "reconfigure"):
        _PROTO.reconfigure(encoding="utf-8")  # -I ignores PYTHONUTF8
    sys.stdout = sys.stderr
    vision = "--sehen" in argv
    args = [a for a in argv if a != "--sehen"]
    if len(args) != 1:
        _send({"ok": False, "error": "Aufruf: helper_worker <modellordner> [--sehen]"})
        return 2
    model_dir = Path(args[0])
    model = tokenizer = None
    reader = LineReader(sys.stdin.fileno())
    while True:
        req = reader.next(None)
        if req is None:
            if reader.eof:
                return 0
            continue
        cmd = req.get("cmd")
        if cmd == "quit":
            return 0
        if cmd == "stop":
            continue  # came after the end of a run: nothing to do
        if cmd == "load":
            if model is None:
                if not model_dir.is_dir():
                    _send({"ok": False, "error": f"Model folder missing: {model_dir.name}", "code": "missing", "name": model_dir.name})
                    continue
                try:
                    if vision:
                        from mlx_vlm import load as vlm_load

                        # tokenizer is the processor here (image preprocessing + tokenizer)
                        model, tokenizer = vlm_load(str(model_dir))
                    else:
                        from mlx_lm import load

                        model, tokenizer = load(str(model_dir))
                except Exception as exc:  # noqa: BLE001
                    _send({"ok": False, "error": f"{exc}"})
                    continue
            _send({"ok": True})
            continue
        if cmd == "generate":
            if model is None or tokenizer is None:
                _send({"error": "Model not loaded."})
                continue
            try:
                _generate(model, tokenizer, req, reader, vision)
            except Exception as exc:  # noqa: BLE001
                _send({"error": f"Helper model error: {exc}"})
            if reader.eof:
                return 0
            continue
        _send({"error": "Unknown command."})


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
