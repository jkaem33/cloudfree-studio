"""Prozess für das Helfer-Modell: liest JSON-Zeilen von stdin, antwortet auf stdout.

Befehle:
- `{"cmd": "load"}` → `{"ok": true}` oder `{"ok": false, "error": "…"}`
- `{"cmd": "generate", "messages": [...], "max_tokens": n}` → `{"text": "…", "tokens": n}`
- `{"cmd": "quit"}` → Prozess endet

Offline: Das Paket `studio_server` setzt beim Import HF_HUB_OFFLINE & Co.; geladen wird
nur aus dem übergebenen lokalen Ordner. Ohne Denken (enable_thinking=False).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import studio_server  # noqa: F401  - setzt die Offline-Variablen vor jedem HF-Import


# Protokoll-Kanal: das echte stdout. Alles, was Bibliotheken drucken, geht nach stderr (main).
_PROTO = sys.stdout


def _send(data: dict) -> None:
    _PROTO.write(json.dumps(data, ensure_ascii=False) + "\n")
    _PROTO.flush()


def main(argv: list[str]) -> int:
    global _PROTO
    _PROTO = sys.stdout
    sys.stdout = sys.stderr
    if len(argv) != 1:
        _send({"ok": False, "error": "Aufruf: helfer_worker <modellordner>"})
        return 2
    model_dir = Path(argv[0])
    model = tokenizer = None
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except ValueError:
            continue
        cmd = req.get("cmd") if isinstance(req, dict) else None
        if cmd == "quit":
            return 0
        if cmd == "load":
            if model is None:
                if not model_dir.is_dir():
                    _send({"ok": False, "error": f"Helfer-Modell fehlt: {model_dir.name}"})
                    continue
                try:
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
                from mlx_lm import stream_generate
                from mlx_lm.sample_utils import make_sampler

                prompt = tokenizer.apply_chat_template(
                    req.get("messages") or [], add_generation_prompt=True, tokenize=False, enable_thinking=False
                )
                text = ""
                tokens = 0
                limit = max(1, min(int(req.get("max_tokens") or 48), 512))
                sampler = make_sampler(temp=0.7, top_p=0.8, top_k=20)
                for r in stream_generate(model, tokenizer, prompt, max_tokens=limit, sampler=sampler):
                    text += r.text
                    tokens = r.generation_tokens
                _send({"text": text, "tokens": tokens})
            except Exception as exc:  # noqa: BLE001
                _send({"error": f"Fehler im Helfer-Modell: {exc}"})
            continue
        _send({"error": "Unbekannter Befehl."})
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
