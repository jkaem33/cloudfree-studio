"""Internationalization: message catalogs (English and German) and the active language.

Which one a new Studio starts with: preferences.first_language. Every text a person can see (API error
details, status reasons, prompts whose output lands in the UI) comes from a catalog
here instead of a string literal in the code. Logs stay English and do not use the
catalog.

Usage::

    from . import i18n
    from .i18n import msg

    i18n.register({
        "jobs.not_found": {"en": "Job not found.", "de": "Auftrag nicht gefunden."},
        "jobs.too_many": {"en": "At most {n} jobs.", "de": "Höchstens {n} Aufträge."},
    })

    raise HTTPException(404, msg("jobs.not_found"))           # language of this request
    msg("jobs.too_many", n=5)                                  # placeholders by name
    msg("jobs.too_many", "de", n=5)                            # explicit language

Which language applies (`current_lang()`):

1. inside an HTTP request: the header `X-Cloudfree-Lang` (`en`, `de`, also `de-DE`),
   set by `LanguageMiddleware`;
2. otherwise (or without a valid header): the stored setting `language` from
   `/api/einstellungen` (provider registered by the app via `set_fallback`);
3. otherwise `en`.

Placeholders are replaced literally (`{name}` -> `str(value)`), never with
`str.format`, so prompts that contain JSON braces stay intact. Format numbers
before passing them (see `fmt_decimal`).
"""

from __future__ import annotations

import contextlib
import logging
import re
from contextvars import ContextVar
from datetime import datetime
from typing import Any, Callable, Iterator, Mapping

log = logging.getLogger("studio.i18n")

SUPPORTED = ("en", "de")
DEFAULT_LANGUAGE = "en"
LANG_HEADER = "x-cloudfree-lang"

_catalog: dict[str, dict[str, str]] = {}
_request_lang: ContextVar[str | None] = ContextVar("cloudfree_lang", default=None)
_fallback: Callable[[], Any] | None = None
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def normalize(value: Any) -> str | None:
    """'de', 'DE', 'de-DE', 'de_DE' -> 'de'; unsupported or empty -> None."""
    if not isinstance(value, str):
        return None
    code = value.strip().lower().replace("_", "-").split("-", 1)[0]
    return code if code in SUPPORTED else None


def register(messages: Mapping[str, Mapping[str, str]]) -> None:
    """Add messages to the catalog. Every key needs an 'en' and a 'de' text.

    Registering the same key twice with the same texts is fine (module reload);
    different texts for an existing key are a programming error.
    """
    for key, texts in messages.items():
        missing = [lang for lang in SUPPORTED if not isinstance(texts.get(lang), str)]
        if missing:
            raise ValueError(f"i18n key {key!r} lacks {', '.join(missing)}")
        entry = {lang: texts[lang] for lang in SUPPORTED}
        old = _catalog.get(key)
        if old is not None and old != entry:
            raise ValueError(f"i18n key {key!r} is registered twice with different texts")
        _catalog[key] = entry


def has(key: str) -> bool:
    return key in _catalog


def keys() -> list[str]:
    return sorted(_catalog)


def set_fallback(provider: Callable[[], Any] | None) -> None:
    """Language outside a request (background work): usually the stored setting."""
    global _fallback
    _fallback = provider


def fallback_lang() -> str:
    if _fallback is not None:
        try:
            lang = normalize(_fallback())
        except Exception:  # noqa: BLE001 - a broken provider must never break a message
            lang = None
        if lang:
            return lang
    return DEFAULT_LANGUAGE


def current_lang() -> str:
    return _request_lang.get() or fallback_lang()


@contextlib.contextmanager
def use_lang(lang: str | None) -> Iterator[str]:
    """Run a block in a given language (tests, background work for a known person)."""
    token = _request_lang.set(normalize(lang))
    try:
        yield current_lang()
    finally:
        _request_lang.reset(token)


def msg(key: str, lang: str | None = None, /, **values: Any) -> str:
    """Text for `key` in `lang` (default: `current_lang()`), placeholders filled in."""
    entry = _catalog.get(key)
    if entry is None:
        log.warning("Missing i18n key %s", key)
        text = key
    else:
        text = entry.get(normalize(lang) or current_lang()) or entry[DEFAULT_LANGUAGE]
    if not values:
        return text
    # One pass: a value that itself contains "{other}" is never filled in again
    return _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)


def all_langs(key: str, **values: Any) -> tuple[str, ...]:
    """The text in every language (to recognize a stored default, for example)."""
    return tuple(msg(key, lang, **values) for lang in SUPPORTED)


def retranslate(stored: Any, keys: tuple[str, ...]) -> Any:
    """A text stored on disk, shown in the current language if it is one of `keys` (no
    placeholders) in any language. Anything else (a detail from an engine, an old free text)
    comes back unchanged."""
    if not isinstance(stored, str):
        return stored
    for key in keys:
        if stored in all_langs(key):
            return msg(key)
    return stored


# ---- Formatting ---------------------------------------------------------------
_WEEKDAYS = {
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "de": ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"),
}
_MONTHS = {
    "en": ("January", "February", "March", "April", "May", "June",
           "July", "August", "September", "October", "November", "December"),
    "de": ("Januar", "Februar", "März", "April", "Mai", "Juni",
           "Juli", "August", "September", "Oktober", "November", "Dezember"),
}


def weekday_name(now: datetime, lang: str | None = None) -> str:
    return _WEEKDAYS[normalize(lang) or current_lang()][now.weekday()]


def long_date(now: datetime, lang: str | None = None) -> str:
    """'December 17, 2026' / '17. Dezember 2026'."""
    code = normalize(lang) or current_lang()
    month = _MONTHS[code][now.month - 1]
    return f"{month} {now.day}, {now.year}" if code == "en" else f"{now.day}. {month} {now.year}"


def fmt_decimal(value: float, digits: int = 1, lang: str | None = None) -> str:
    """1.5 -> '1.5' (en) / '1,5' (de)."""
    text = f"{value:.{digits}f}"
    return text.replace(".", ",") if (normalize(lang) or current_lang()) == "de" else text


# ---- Request language ---------------------------------------------------------
def header_lang(headers: Mapping[str, str] | None) -> str | None:
    if not headers:
        return None
    return normalize(headers.get(LANG_HEADER) or headers.get("X-Cloudfree-Lang"))


def request_lang(request: Any) -> str:
    """FastAPI dependency / helper: language of this request."""
    lang = header_lang(getattr(request, "headers", None))
    return lang or current_lang()


class LanguageMiddleware:
    """Pure ASGI middleware (keeps SSE streams intact): sets the language for this request.

    Header `X-Cloudfree-Lang` first, else the stored setting (`set_fallback`), else 'en'.
    """

    def __init__(self, app, fallback: Callable[[], Any] | None = None) -> None:
        self.app = app
        self.fallback = fallback

    async def __call__(self, scope, receive, send):
        if scope.get("type") not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        lang = None
        for name, value in scope.get("headers", []):
            if name.decode("latin-1").lower() == LANG_HEADER:
                lang = normalize(value.decode("latin-1"))
                break
        if lang is None and self.fallback is not None:
            try:
                lang = normalize(self.fallback())
            except Exception:  # noqa: BLE001
                lang = None
        token = _request_lang.set(lang)
        try:
            return await self.app(scope, receive, send)
        finally:
            _request_lang.reset(token)
