"""Applies the chat template of a model that is not from Studio's catalog, in a process of its own.

A chat template is a small program (Jinja) from the model's page. Its sandbox keeps it away from files and from
Python, but it can compute forever, and nothing can end a thread of the server. A process can be ended: when
the person presses Stop, and at a deadline. It stays ready between two messages, so its libraries are
imported once, while the weights load.

The tokenizer has expressions of the same author. So the process also turns every text into tokens, and the server gets
only their numbers (llm.MlxBackend._encode). mlx-vlm insists on doing that itself, in the server: therefore each prompt is
tried here before anybody else sees it (tokenizer_check.py says what the file itself may contain).

    python -IB -m studio_server.chat_template FOLDER text|vision

One JSON line {"messages", "thinking", "tools"} in, one line {"prompt"} or {"error"} out; or {"text"} in and {"ids"} out.
{"ready"} comes first.
"""
import json
import sys
import threading
import time
from pathlib import Path

from . import i18n
from .helper import HelperError, SubprocessHelper

READY_SECONDS = 60
RENDER_SECONDS = 10
PROMPT_CHARS = 8_000_000  # far more than any context holds
TOKEN_CHARS = 10_000  # in one token; the longest known ones have a few hundred, and an answer repeats them

i18n.register({
    "chat_template.late": {
        "en": "This model could not prepare the question in time. Something in its files is not right. Choose another chat model under Models.",
        "de": "Dieses Modell konnte die Frage nicht rechtzeitig vorbereiten. In seinen Dateien stimmt etwas nicht. Wähl unter Modelle ein anderes Modell für den Chat.",
    },
    "chat_template.failed": {
        "en": "This model could not prepare the question: something in its files is not right ({error}). Choose another chat model under Models.",
        "de": "Dieses Modell konnte die Frage nicht vorbereiten: In seinen Dateien stimmt etwas nicht ({error}). Wähl unter Modelle ein anderes Modell für den Chat.",
    },
})


class Stopped(Exception):
    """The person pressed Stop while the template ran."""


class TemplateProcess(SubprocessHelper):
    def __init__(self, folder, mode, argv=None):
        self.mode = mode
        super().__init__(folder, argv or [sys.executable, "-IB", "-m", "studio_server.chat_template", str(folder), mode])

    def start(self):
        """Without waiting: the process imports its libraries while the weights load."""
        if self.proc is None or self.proc.poll() is not None:
            self._kill()
            try:
                self._start()
            except HelperError as exc:
                raise RuntimeError(str(exc)) from exc

    def unload(self):
        self._kill()  # nothing to save, and a template that never ends reads no request

    def render(self, messages, thinking, tools=None, stop=None):
        return self._ask({"messages": messages, "thinking": thinking, "tools": tools}, stop)["prompt"]

    def encode(self, text):
        """The tokens of a text; of one that is longer than the context only as many as the context has."""
        return self._ask({"text": text})["ids"]

    def _ask(self, request, stop=None):
        def poll():
            if stop is not None and stop.is_set():
                raise Stopped

        try:
            self.start()
            if not self._ready:
                self._answer(READY_SECONDS, poll)
                self._ready = True
            self._write(request)
            return self._answer(RENDER_SECONDS, poll)
        except Stopped:
            self._kill()
            raise
        except HelperError as exc:
            self._kill()
            raise RuntimeError(str(exc)) from exc

    def _answer(self, seconds, poll):
        until = time.monotonic() + seconds
        try:
            answer = self._read(until, poll)
        except HelperError as exc:
            late = time.monotonic() >= until
            raise HelperError(i18n.msg("chat_template.late") if late
                              else i18n.msg("chat_template.failed", error="exit")) from exc
        if "error" in answer:
            raise HelperError(i18n.msg("chat_template.failed", error=answer["error"]))
        return answer


def renderer(folder, mode):
    """The same calls as in llm.MlxBackend.render_prompt, and its tokenizer: (render, tokenizer)."""
    from .llm import NO_FOREIGN_CODE, _template_message, vision_messages

    if mode == "vision":
        from mlx_vlm import apply_chat_template
        from mlx_vlm.utils import load_config, load_processor

        processor, config = load_processor(folder), load_config(folder)

        def render(messages, thinking, tools):
            prompt, total = vision_messages(messages)
            return apply_chat_template(processor, config, prompt, num_images=total, enable_thinking=thinking,
                                       **({"tools": tools} if tools else {}))
        return render, getattr(processor, "tokenizer", processor)
    from mlx_lm.utils import load_tokenizer

    tokenizer = load_tokenizer(folder, NO_FOREIGN_CODE)

    def render(messages, thinking, tools):
        return tokenizer.apply_chat_template([_template_message(m) for m in messages], add_generation_prompt=True,
                                             tokenize=False, enable_thinking=thinking, **({"tools": tools} if tools else {}))
    return render, tokenizer


def main(folder, mode):
    import os

    from .llm import CONTEXT_LIMIT
    from .worker_host import watch

    # A template that never ends does not see that the server is gone
    threading.Thread(target=watch, args=(os.getppid(),), daemon=True).start()
    channel, sys.stdout = sys.stdout, sys.stderr  # what the libraries print is not part of the answers

    def send(data):
        channel.write(json.dumps(data) + "\n")
        channel.flush()

    try:
        render, tokenizer = renderer(Path(folder), mode)
        if any(len(token) > TOKEN_CHARS for token in tokenizer.get_vocab()):
            raise ValueError
    except Exception as exc:  # noqa: BLE001
        send({"error": type(exc).__name__})
        return
    send({"ready": True})
    for line in sys.stdin:
        request = json.loads(line)
        try:
            if "text" in request:
                send({"ids": tokenizer.encode(request["text"], add_special_tokens=False)[:CONTEXT_LIMIT]})
                continue
            prompt = render(request["messages"], request["thinking"], request["tools"])
            if not isinstance(prompt, str) or len(prompt) > PROMPT_CHARS:
                raise ValueError
            tokenizer.decode(tokenizer.encode(prompt, add_special_tokens=False))
            send({"prompt": prompt})
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as exc:  # noqa: BLE001 - a tokenizer written in Rust can fail with a PanicException
            send({"error": type(exc).__name__})


if __name__ == "__main__":
    main(*sys.argv[1:])
