"""Skills as files: SKILL.md, the form other AI apps use too (Agent Skills).

    ---
    name: meeting-minutes
    description: Use this when the user pastes notes from a meeting.
    ---
    The instruction as Markdown.

`read()` takes a SKILL.md, a plain Markdown or text file or a .zip with skill folders and gives a list
of drafts; nothing is saved. Of a .zip only the files named SKILL.md are unpacked, in memory and with
limits; what else is in it is counted and named, never opened: Studio does not run scripts of a skill.
A draft holds only what can be seen: what the person reads before saving is all the model gets.
`write()` and `write_all()` are the way back.

The front matter is read by a small parser for what such files hold: plain and quoted values, values
over several lines (`|`, `>`), and one level below `metadata`. Anything else is skipped, so a file with
more keys than Studio knows still loads. YAML itself is not needed and not used.
"""

from __future__ import annotations

import io
import json
import re
import unicodedata
import zipfile
import zlib
from typing import Any

from .i18n import register as texts
from .skills import NAME_MAX, TEXT_MAX, WHEN_MAX
from .visible_text import visible

FILE_BYTES = 512 * 1024  # one SKILL.md
ZIP_BYTES = 20 * 1024 * 1024
UNPACKED_BYTES = 4 * 1024 * 1024  # all SKILL.md of one archive together
ZIP_ENTRIES = 5_000
FOUND_MAX = 100
NAMED_MAX = 20
MARKDOWN = (".md", ".markdown", ".txt", ".text")
ARCHIVES = (".zip", ".skill")

texts({
    "skillfiles.type": {
        "en": "Skills come as SKILL.md, as a Markdown or text file, or as a .zip with skill folders.",
        "de": "Skills kommen als SKILL.md, als Markdown- oder Textdatei oder als .zip mit Skill-Ordnern.",
    },
    "skillfiles.broken_zip": {"en": "This .zip file cannot be opened.", "de": "Diese .zip-Datei lässt sich nicht öffnen."},
    "skillfiles.no_skill": {"en": "There is no SKILL.md in this .zip file.", "de": "In dieser .zip-Datei ist keine SKILL.md."},
    "skillfiles.too_big": {"en": "This file is too big for a skill.", "de": "Diese Datei ist zu groß für einen Skill."},
    "skillfiles.empty": {"en": "The file is empty.", "de": "Die Datei ist leer."},
    "skillfiles.not_text": {"en": "This file holds no text.", "de": "In dieser Datei steht kein Text."},
})


class SkillFileError(ValueError):
    """`key`: text for the page."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


# ---- Front matter ------------------------------------------------------------------------------
_KEY = re.compile(r"[A-Za-z_][\w .-]*")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "", "a": "", "b": "", "e": "", "f": "", "v": "", "N": "\n", "_": "\u00a0", " ": " ",
            '"': '"', "/": "/", "\\": "\\"}


def _unescape(text: str) -> str:
    def one(m: re.Match[str]) -> str:
        if m[1]:
            try:
                return chr(int(m[1][1:], 16))
            except (ValueError, OverflowError):
                return ""
        return _ESCAPES.get(m[2], m[2])

    text = re.sub(r"\\(?:(x[0-9A-Fa-f]{2}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8})|(.))", one, text)
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")  # \ud83d\ude00 is one character


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _folded(lines: list[str]) -> str:
    """Lines of one value as YAML joins them: a line break is a space, an empty line a line break."""
    out = ""
    for line in lines:
        line = line.strip()
        out += "\n" if not line else (" " if out and not out.endswith("\n") else "") + line
    return out.strip()


def _value(first: str, more: list[str]) -> str:
    """The value after a key; `more`: the indented lines below it."""
    first = first.strip()
    block = re.fullmatch(r"([|>])[-+0-9]*(?:\s+#.*)?", first)
    if block:
        depth = min((_indent(line) for line in more if line.strip()), default=0)
        lines = [line[depth:].rstrip() for line in more]
        if block[1] == "|":
            return "\n".join(lines).strip()
        return _folded(lines)
    if first[:1] in ("'", '"'):
        quote, text = first[0], first[1:]
        for line in more:
            text += "\n" + line
        if quote == "'":
            end = re.match(r"((?:[^']|'')*)'", text)
            raw = end[1] if end else text
            return _folded(raw.split("\n")).replace("''", "'")
        end = re.match(r'((?:[^"\\]|\\.)*)"', text, re.S)
        return _unescape(_folded((end[1] if end else text).split("\n")))
    lines = [re.split(r"(?:^|\s)#", line, maxsplit=1)[0] for line in (first, *more)]
    return _folded(lines)


def front_matter(text: str) -> tuple[dict[str, str], str]:
    """(values, text below). Keys are lower case; one below `metadata` is "metadata.title". ({}, text) without front matter."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    opened = re.match(r"\s*---[ \t]*\n", text)
    if not opened:
        return {}, text
    closed = re.search(r"^(?:---|\.\.\.)[ \t]*(?:\n|$)", text[opened.end():], re.M)
    if not closed:
        return {}, text
    head = text[opened.end():opened.end() + closed.start()].split("\n")
    return _values(head), text[opened.end() + closed.end():]


def _pair(line: str) -> tuple[str, str] | None:
    """"key: value" as (key, value). Split first: a pattern for the whole line takes minutes for one long line."""
    key, colon, value = line.partition(":")
    key = key.rstrip()
    return (key, value.strip()) if colon and (not value or value[0].isspace()) and _KEY.fullmatch(key) else None


def _values(lines: list[str], prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        found = _pair(line)
        if not found:
            continue
        start = i
        while i < len(lines) and (not lines[i].strip() or lines[i][:1] in (" ", "\t")):
            i += 1
        more = lines[start:i]
        while more and not more[-1].strip():
            more.pop()
        key, first = prefix + found[0].lower(), found[1]
        if not first and more and not prefix:
            depth = min(_indent(line) for line in more if line.strip())
            below = _values([line[depth:] for line in more], key + ".")
            if below:
                out.update(below)
                continue
        if key not in out:
            out[key] = _value(first, more)
    return out


# ---- One file ----------------------------------------------------------------------------------
def _words(name: str) -> str:
    """"meeting-minutes" is how other apps have to write a name; people read "Meeting minutes"."""
    if re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", name):
        name = re.sub(r"[-_]", " ", name)
        return name[:1].upper() + name[1:]
    return name


def _line(text: str) -> str:
    return " ".join(visible(" ".join(text.split())).split())


def draft(text: str, fallback: str = "") -> dict[str, Any]:
    """{"name", "when", "text", "problems"} from a SKILL.md or any Markdown. `problems`: what has to be changed before it can be
    saved: "name", "when", "text" (missing) or "name_long", "when_long", "text_long". Nothing is cut."""
    values, body = front_matter(text)
    body = "\n".join(line.rstrip() for line in visible(body.replace("\r\n", "\n")).split("\n")).strip()
    heading = re.match(r"#{1,2}\s+(.+)", body)
    name = values.get("metadata.title") or _words(values.get("name", ""))
    if not name and heading:
        name = re.sub(r"[*_`]", "", heading[1].rstrip("# "))
    name = _line(name) or _line(_words(fallback))
    when = _line(values.get("description") or values.get("when") or "")
    problems = [key if not value else f"{key}_long"
                for key, value, most in (("name", name, NAME_MAX), ("when", when, WHEN_MAX), ("text", body, TEXT_MAX))
                if not value or len(value) > most]
    return {"name": name, "when": when, "text": body, "problems": problems}


def _decode(data: bytes) -> str:
    if len(data) > FILE_BYTES:
        raise SkillFileError("skillfiles.too_big")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", "replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", "replace")
    if "\x00" in text:
        raise SkillFileError("skillfiles.not_text")
    if not text.strip():
        raise SkillFileError("skillfiles.empty")
    return text


def _stem(name: str) -> str:
    return re.sub(r"\.[^.]*$", "", name)


def read(name: str, data: bytes) -> dict[str, Any]:
    """{"skills": [draft with "source"], "left_out": names, "left_out_count"}. Raises SkillFileError."""
    lower = name.lower()
    if data[:2] == b"PK" and not lower.endswith(MARKDOWN) or lower.endswith(ARCHIVES):
        return _read_zip(name, data)
    if not lower.endswith(MARKDOWN):
        raise SkillFileError("skillfiles.type")
    stem = _stem(name)
    return {"skills": [{**draft(_decode(data), "" if stem.lower() == "skill" else stem), "source": name}], "left_out": [], "left_out_count": 0}


def _read_zip(name: str, data: bytes) -> dict[str, Any]:
    if len(data) > ZIP_BYTES:
        raise SkillFileError("skillfiles.too_big")
    found: list[dict[str, Any]] = []
    others: list[str] = []
    count, left = 0, UNPACKED_BYTES
    wrong: SkillFileError | None = None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > ZIP_ENTRIES:
                raise SkillFileError("skillfiles.too_big")
            for entry in entries:
                parts = [p for p in re.split(r"[/\\]", entry.filename) if p]
                if entry.is_dir() or not parts or "__MACOSX" in parts or parts[-1] == ".DS_Store":
                    continue
                if parts[-1].lower() == "skill.md" and len(found) < FOUND_MAX:
                    try:
                        # With a password, or packed with a method that Python may unpack without a limit
                        if entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                            raise SkillFileError("skillfiles.broken_zip")
                        with archive.open(entry) as file:
                            raw = file.read(FILE_BYTES + 1)
                        left -= len(raw)
                        if left < 0:
                            break
                        text = _decode(raw)
                        found.append({**draft(text, parts[-2] if len(parts) > 1 else _stem(name)), "source": f"{name}: {'/'.join(parts)}"[-200:]})
                        continue
                    except SkillFileError as exc:  # the others are still good
                        wrong = exc
                count += 1
                if len(others) < NAMED_MAX:
                    others.append("/".join(parts)[-120:])
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, OSError, EOFError, ValueError) as exc:
        if isinstance(exc, SkillFileError):
            raise
        raise SkillFileError("skillfiles.broken_zip") from exc
    if left < 0:
        raise SkillFileError("skillfiles.too_big")
    if not found:
        raise wrong or SkillFileError("skillfiles.no_skill")
    return {"skills": found, "left_out": others, "left_out_count": count}


# ---- Writing -----------------------------------------------------------------------------------
def slug(name: str) -> str:
    """Name of the folder and of the skill for other apps: small letters, digits and hyphens, at most 64."""
    for special, plain in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        name = name.lower().replace(special, plain)
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", name).strip("-")[:64].strip("-") or "skill"


def write(skill: dict[str, Any]) -> str:
    """A skill as SKILL.md. A string in JSON is one in YAML too."""
    def text(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)

    head = [f"name: {slug(skill['name'])}", f"description: {text(skill['when'])}"]
    if _words(slug(skill["name"])) != skill["name"]:
        head += ["metadata:", f"  title: {text(skill['name'])}"]
    return "---\n" + "\n".join(head) + f"\n---\n\n{skill['text']}\n"


def write_all(skills: list[dict[str, Any]]) -> bytes:
    """All skills as a .zip: one folder with a SKILL.md for each."""
    out = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for skill in skills:
            base = folder = slug(skill["name"])
            n = 2
            while folder in used:
                folder, n = f"{base[:60]}-{n}", n + 1
            used.add(folder)
            archive.writestr(f"{folder}/SKILL.md", write(skill))
    return out.getvalue()
