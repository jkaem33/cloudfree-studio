"""Prozess für das Helfer-Modell: liest JSON-Zeilen von stdin, antwortet auf stdout.

Befehle:
- `{"cmd": "load"}` → `{"ok": true}` oder `{"ok": false, "error": "…"}`
- `{"cmd": "generate", "messages": [...], "max_tokens": n}` → `{"text": "…", "tokens": n}`
- `{"cmd": "generate", …, "stream": true}` → mehrere `{"delta": "…"}`, zum Schluss
  `{"text": "…", "tokens": n, "done": true}` (mit `"stopped": true`, wenn `stop` kam)
- `{"cmd": "stop"}` während eines gestreamten Laufs → der Lauf endet nach dem nächsten Token
- `{"cmd": "quit"}` → Prozess endet

Mit `--sehen` lädt der Prozess dasselbe Modell über mlx-vlm (Qwen3.5 4B bringt einen
Bild-Encoder mit). Dann dürfen eigene Nachrichten `images: [pfade]` tragen; Studio nutzt
das für die Bildbeschreibungen im Leerlauf (Galerie-Suche). Ohne Bilder antwortet der
Bildmodus wie der Textmodus.

stdin wird ungepuffert über den Dateideskriptor gelesen (eigener Zeilenpuffer): So sieht
`select` eine Stopp-Zeile auch, während das Modell schreibt.

Offline: Das Paket `studio_server` setzt beim Import HF_HUB_OFFLINE & Co.; geladen wird
nur aus dem übergebenen lokalen Ordner. Ohne Denken (enable_thinking=False).
"""

from __future__ import annotations

import json
import os
import select
import sys
from pathlib import Path
from typing import Any

import studio_server  # noqa: F401  - setzt die Offline-Variablen vor jedem HF-Import


# Protokoll-Kanal: das echte stdout. Alles, was Bibliotheken drucken, geht nach stderr (main).
_PROTO = sys.stdout
MAX_TOKENS_LIMIT = 512


def _send(data: dict) -> None:
    _PROTO.write(json.dumps(data, ensure_ascii=False) + "\n")
    _PROTO.flush()


class LineReader:
    """JSON-Zeilen von einem Dateideskriptor, ohne Pythons Lesepuffer."""

    def __init__(self, fd: int) -> None:
        self.fd = fd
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
        """Nächster Befehl; None bei Zeitablauf (timeout=0: nur nachsehen) oder Ende."""
        while True:
            req = self._take()
            if req is not None:
                return req
            if self.eof:
                return None
            ready, _, _ = select.select([self.fd], [], [], timeout)
            if not ready:
                return None
            chunk = os.read(self.fd, 65536)
            if not chunk:
                self.eof = True
                return None
            self.buf += chunk


def _vision_stream(model: Any, processor: Any, messages: list[dict[str, Any]], limit: int):
    """mlx-vlm: Bildmarken vor dem Text der eigenen Nachricht, Pfade als `image=[…]`."""
    from mlx_vlm import apply_chat_template
    from mlx_vlm import stream_generate as vlm_stream_generate

    from .llm import flat_images, vision_messages

    prompt_messages, total = vision_messages(messages)
    prompt = apply_chat_template(processor, model.config, prompt_messages, num_images=total, enable_thinking=False)
    images = flat_images(messages)
    return vlm_stream_generate(
        model, processor, prompt, image=images or None, max_tokens=limit, temperature=0.7, top_p=0.8, top_k=20
    )


def _text_stream(model: Any, tokenizer: Any, messages: list[dict[str, Any]], limit: int):
    from mlx_lm import stream_generate
    from mlx_lm.sample_utils import make_sampler

    prompt = tokenizer.apply_chat_template(
        [{"role": m.get("role"), "content": m.get("content")} for m in messages],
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
            # Stopp-Zeile? (ohne zu warten)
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
    sys.stdout = sys.stderr
    vision = "--sehen" in argv
    args = [a for a in argv if a != "--sehen"]
    if len(args) != 1:
        _send({"ok": False, "error": "Aufruf: helfer_worker <modellordner> [--sehen]"})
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
            continue  # kam nach dem Ende eines Laufs: nichts zu tun
        if cmd == "load":
            if model is None:
                if not model_dir.is_dir():
                    _send({"ok": False, "error": f"Helfer-Modell fehlt: {model_dir.name}"})
                    continue
                try:
                    if vision:
                        from mlx_vlm import load as vlm_load

                        # tokenizer ist hier der Prozessor (Bildvorverarbeitung + Tokenizer)
                        model, tokenizer = vlm_load(str(model_dir))
                    else:
                        from mlx_lm import load

                        model, tokenizer = load(str(model_dir))
                except Exception as exc:  # noqa: BLE001
                    _send({"ok": False, "error": f"Helfer-Modell ließ sich nicht laden: {exc}"})
                    continue
            _send({"ok": True})
            continue
        if cmd == "generate":
            if model is None or tokenizer is None:
                _send({"error": "Helfer-Modell nicht geladen."})
                continue
            try:
                _generate(model, tokenizer, req, reader, vision)
            except Exception as exc:  # noqa: BLE001
                _send({"error": f"Fehler im Helfer-Modell: {exc}"})
            if reader.eof:
                return 0
            continue
        _send({"error": "Unbekannter Befehl."})


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
