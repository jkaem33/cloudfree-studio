"""Ask the running Studio something from the terminal: `python -m studio_server.ask "question"`.

`./studio` (macOS, Linux) and `studio.ps1` (Windows) in the repository call this. What comes through a pipe is added
to the question: `cat notes.txt | ./studio "Summarize this"`. It uses the local API of the Studio that is running, with
its rules and limits. It finds the token and the port in the data folder, which only the same account can read, never
prints the token and never switches the API on. Only the standard library, and only 127.0.0.1. The token and the
question go only to a program of this account (`listener.far_end`).
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import config, i18n, listener, platform_support
from .i18n import msg

i18n.register({
    "ask.about": {"en": "Ask the running Cloudfree Studio something. Text from a pipe is added to the question.",
                  "de": "Frag das laufende Cloudfree Studio etwas. Text aus einer Pipe kommt zur Frage dazu."},
    "ask.arg.question": {"en": "the question; can be left out if text comes from a pipe",
                         "de": "die Frage; kann fehlen, wenn Text aus einer Pipe kommt"},
    "ask.arg.think": {"en": "let the model think first and show its thoughts (on stderr)",
                      "de": "das Modell erst nachdenken lassen und die Gedanken zeigen (auf stderr)"},
    "ask.arg.json": {"en": "answer with one checked JSON object", "de": "mit einem geprüften JSON-Objekt antworten"},
    "ask.arg.no_stream": {"en": "print the answer only when it is complete", "de": "die Antwort erst ausgeben, wenn sie fertig ist"},
    "ask.arg.system": {"en": "how to answer, for example “in one sentence”", "de": "wie geantwortet werden soll, zum Beispiel „in einem Satz“"},
    "ask.arg.max": {"en": "at most this many tokens (1 to 8192)", "de": "höchstens so viele Token (1 bis 8192)"},
    "ask.arg.port": {"en": "port of Studio, if it is not found by itself", "de": "Port von Studio, falls er nicht von selbst gefunden wird"},
    "ask.arg.lang": {"en": "language of the messages of this command", "de": "Sprache der Meldungen dieses Befehls"},
    "ask.empty": {"en": "Ask something, for example: {name} \"What is a haiku?\"", "de": "Stell eine Frage, zum Beispiel: {name} \"Was ist ein Haiku?\""},
    "ask.binary": {"en": "What came through the pipe is not text.", "de": "Was aus der Pipe kam, ist kein Text."},
    "ask.off": {"en": "The local API is off. Switch it on in Studio under Settings › Local API, then try again.",
                "de": "Die lokale API ist aus. Schalte sie in Studio unter Einstellungen › Lokale API ein und versuch es dann noch einmal."},
    "ask.no_access": {"en": "This account may not read the settings of this Studio ({path}).",
                      "de": "Dieses Konto darf die Einstellungen dieses Studios nicht lesen ({path})."},
    "ask.not_running": {"en": "Studio does not run (nothing answers at 127.0.0.1:{port}). Start it, then try again. "
                              "If it uses another port, add --port.",
                        "de": "Studio läuft nicht (an 127.0.0.1:{port} antwortet nichts). Starte es und versuch es dann noch einmal. "
                              "Wenn es einen anderen Port benutzt, gib --port an."},
    "ask.other_program": {"en": "At 127.0.0.1:{port} another program answers, not Studio. Add --port with the right number.",
                          "de": "An 127.0.0.1:{port} antwortet ein anderes Programm, nicht Studio. Gib mit --port die richtige Nummer an."},
    "ask.other_account": {"en": "At 127.0.0.1:{port} a program of another account of this computer answers. "
                                "It got neither your question nor the token. Start Studio in your account, then try again.",
                          "de": "An 127.0.0.1:{port} antwortet ein Programm eines anderen Kontos dieses Computers. "
                                "Es hat weder deine Frage noch das Token bekommen. Starte Studio in deinem Konto und versuch es dann noch einmal."},
    "ask.unknown_account": {"en": "This command cannot see which account of this computer the program at 127.0.0.1:{port} belongs to. "
                                  "It got neither your question nor the token. Try again in a moment, or ask in Studio itself.",
                            "de": "Dieser Befehl sieht nicht, zu welchem Konto dieses Computers das Programm an 127.0.0.1:{port} gehört. "
                                  "Es hat weder deine Frage noch das Token bekommen. Versuch es gleich noch einmal oder frag in Studio selbst."},
    "ask.lost": {"en": "The connection to Studio broke off.", "de": "Die Verbindung zu Studio ist abgerissen."},
    "ask.cut": {"en": "The answer stops here because it reached the length limit.",
                "de": "Die Antwort hört hier auf, weil die Höchstlänge erreicht ist."},
})

OK, FAILED, USAGE, NOT_RUNNING, API_OFF, CUT = 0, 1, 2, 3, 4, 5
HOST = "127.0.0.1"
WAIT_SECONDS = 1800  # an image job can come first; while Studio waits, it sends a sign of life every 15 seconds
# studio.ps1 hands over here what Windows PowerShell would take apart, with this character between the words
WORDS_ENV, WORDS_BETWEEN = "STUDIO_ASK_ARGS", "\x1f"
# A text could make a terminal hide what stands there, or fill the clipboard
CONTROL = {code: None for code in (*range(32), *range(127, 160)) if chr(code) not in "\n\t"}


class Problem(Exception):
    def __init__(self, code: int, text: str) -> None:
        super().__init__(text)
        self.code = code


def _data_file(name: str) -> Path:
    home = platform_support.default_home()
    layout = config.detect_layout(home)
    return config.top_dir(home, "data", layout) / config._pick(config.DATA_NAMES[name], layout)


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except PermissionError:
        raise Problem(FAILED, msg("ask.no_access", path=path)) from None
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _language(argv: list[str]) -> str:
    """Before the arguments are read, because their help is in this language, too."""
    for i, word in enumerate(argv):
        chosen = word[7:] if word.startswith("--lang=") else argv[i + 1] if word == "--lang" and i + 1 < len(argv) else None
        if i18n.normalize(chosen):
            return i18n.normalize(chosen)
    try:
        return i18n.normalize(_read(_data_file("settings")).get("language")) or i18n.DEFAULT_LANGUAGE
    except Problem:
        return i18n.DEFAULT_LANGUAGE


def _piped() -> str:
    """The text of the pipe; empty when the person types in a terminal."""
    if sys.stdin is None or sys.stdin.isatty():
        return ""
    data = sys.stdin.buffer.read()
    try:
        text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")
    if "\x00" in text:
        raise Problem(USAGE, msg("ask.binary"))
    return text.strip()


def _parser(name: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=name, description=msg("ask.about"), allow_abbrev=False)
    parser.add_argument("question", nargs="*", help=msg("ask.arg.question"))
    parser.add_argument("--think", action="store_true", help=msg("ask.arg.think"))
    parser.add_argument("--json", action="store_true", help=msg("ask.arg.json"))
    parser.add_argument("--no-stream", action="store_true", help=msg("ask.arg.no_stream"))
    parser.add_argument("--system", metavar="TEXT", help=msg("ask.arg.system"))
    parser.add_argument("--max-tokens", type=int, metavar="N", help=msg("ask.arg.max"))
    parser.add_argument("--port", type=int, help=msg("ask.arg.port"))
    parser.add_argument("--lang", choices=i18n.SUPPORTED, help=msg("ask.arg.lang"))
    return parser


def _port(given: int | None, saved: Any) -> int:
    wanted = (given, os.environ.get("STUDIO_PORT"), saved, 8790)
    return next(int(p) for p in wanted if str(p or "").isdecimal() and 0 < int(p) < 65536)


def _is_studio(port: int) -> None:
    """The token goes only to a Studio. Whose Studio, `_ask` looks at."""
    connection = http.client.HTTPConnection(HOST, port, timeout=10)
    try:
        connection.request("GET", "/api/status")
        answer = json.loads(connection.getresponse().read(4 * 1024 * 1024))
        if not (isinstance(answer, dict) and ("llm" in answer or "code" in answer)):
            raise ValueError
    except ConnectionRefusedError:
        raise Problem(NOT_RUNNING, msg("ask.not_running", port=port)) from None
    except (OSError, http.client.HTTPException, ValueError):
        raise Problem(NOT_RUNNING, msg("ask.other_program", port=port)) from None
    finally:
        connection.close()


class ReadEnough(Exception):
    """The program behind our own pipe (`| head`) wants no more."""


def _write(text: str, stream: Any = None) -> None:
    stream = stream or sys.stdout
    try:
        stream.write(text.translate(CONTROL) if stream.isatty() else text)
        stream.flush()
    except BrokenPipeError:
        raise ReadEnough from None


def _streamed(response: http.client.HTTPResponse, think: bool) -> int:
    """Print an answer while it is written. Returns the exit code."""
    finish, thinking, last = None, False, "\n"
    for line in response:
        if not line.startswith(b"data:"):
            continue  # ": ping" while Studio waits or loads the model
        data = line[5:].strip()
        if data == b"[DONE]":
            break
        chunk = json.loads(data)
        if "error" in chunk:
            _write("" if last == "\n" else "\n")
            raise Problem(FAILED, str(chunk["error"].get("message")))
        for choice in chunk.get("choices", ()):
            delta = choice.get("delta") or {}
            if think and delta.get("reasoning_content"):
                thinking = True
                _write(delta["reasoning_content"], sys.stderr)
            if delta.get("content"):
                if thinking:
                    thinking = False
                    _write("\n\n", sys.stderr)
                last = delta["content"][-1]
                _write(delta["content"])
            finish = choice.get("finish_reason") or finish
    if last != "\n":
        _write("\n")
    if finish is None:
        raise Problem(FAILED, msg("ask.lost"))
    return finish


def _ask(args: argparse.Namespace, port: int, token: str, content: str) -> int:
    stream = not args.no_stream and not args.json
    body: dict[str, Any] = {"messages": [{"role": "user", "content": content}], "stream": stream, "reasoning": args.think}
    if args.system:
        body["messages"].insert(0, {"role": "system", "content": args.system})
    if args.max_tokens:
        body["max_tokens"] = args.max_tokens
    if args.json:
        body["response_format"] = {"type": "json_object"}
    connection = http.client.HTTPConnection(HOST, port, timeout=WAIT_SECONDS)
    try:
        connection.connect()  # first: the look is at the program that holds this connection, and the question goes through it
        whose = listener.far_end(connection.sock.getsockname(), connection.sock.getpeername())
        if whose != listener.OWN:
            raise Problem(NOT_RUNNING, msg("ask.other_account" if whose == listener.OTHER else "ask.unknown_account", port=port))
        connection.request("POST", "/v1/chat/completions", json.dumps(body).encode("utf-8"), {
            "Authorization": f"Bearer {token}", "Content-Type": "application/json", "X-Cloudfree-Lang": i18n.current_lang()})
        response = connection.getresponse()
        if response.status != 200:
            answer = json.loads(response.read())
            error = answer.get("error")
            if isinstance(error, dict) and error.get("code") == "not_enabled":
                raise Problem(API_OFF, msg("ask.off"))
            raise Problem(FAILED, str(error.get("message") if isinstance(error, dict) else answer.get("detail")))
        if stream:
            finish = _streamed(response, args.think)
        else:
            choice = json.loads(response.read())["choices"][0]
            if args.think and choice["message"].get("reasoning_content"):
                _write(choice["message"]["reasoning_content"] + "\n\n", sys.stderr)
            _write((choice["message"]["content"] or "") + "\n")
            finish = choice["finish_reason"]
    except (http.client.HTTPException, OSError, ValueError, KeyError, IndexError):
        raise Problem(FAILED, msg("ask.lost")) from None
    finally:
        connection.close()  # Studio stops writing when nobody listens any more
    if finish == "length":
        _write(msg("ask.cut") + "\n", sys.stderr)
        return CUT
    return OK


def _words() -> list[str]:
    handed = os.environ.pop(WORDS_ENV, None)
    return sys.argv[1:] or (handed.split(WORDS_BETWEEN) if handed else [])


def main(argv: list[str] | None = None) -> int:
    argv = _words() if argv is None else argv
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # a pipe on Windows has the old code page
    name = os.environ.get("STUDIO_ASK_NAME") or "python -m studio_server.ask"
    with i18n.use_lang(_language(argv)):
        try:
            parser = _parser(name)
            args = parser.parse_args(argv)
            if args.max_tokens is not None and not 1 <= args.max_tokens <= 8192:
                parser.error(msg("ask.arg.max"))
            content = "\n\n".join(filter(None, (" ".join(args.question).strip(), _piped())))
            if not content:
                raise Problem(USAGE, msg("ask.empty", name=name))
            saved = _read(_data_file("local_api"))
            port = _port(args.port, saved.get("port"))
            _is_studio(port)
            token = saved.get("token")
            if not saved.get("enabled") or not isinstance(token, str):
                raise Problem(API_OFF, msg("ask.off"))
            return _ask(args, port, token, content)
        except Problem as problem:
            _write(f"{problem}\n", sys.stderr)
            return problem.code
        except KeyboardInterrupt:
            _write("\n", sys.stderr)
            return 130
        except ReadEnough:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # Python flushes once more at the end
            return OK


if __name__ == "__main__":
    sys.exit(main())
