"""What two notes about the person have to do with each other: the same, or something else about the same thing.

Words only, no model. `covers` says that a note needs not be saved (or suggested) again, `against` that the
person should decide between two of them. Both compare the words of a note part by part, each with who it is
about and whether it is denied or over ("nicht", "kein", "never", "war"): "Ich trinke keinen Alkohol" is not
what "Ich trinke Alkohol" says, although nearly every word is the same. `against` also knows things of which
a person has one (`_ONE_OF_A_KIND`): where they live, their name, the language of the answers.

A wrong yes of `against` costs one click ("Keep both"); a wrong yes of `covers` would drop what the person
said without a word. So `covers` is the strict one.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from .chat_search import _ENDINGS, fold_plain

# For what was suggested or refused before: so much of a new text must be in an old one to count as the same
SAME_SHARE = 0.75

_NOT = re.compile(r"\b(?:nicht|kein\w*|nie|niemals|weder|ohne|not|no|never|neither|without|cannot|dont|doesnt)\b|n't\b")
_OVER = re.compile(r"\b(?:war|waren|hatte|hatten|fruher|ehemals|was|were|had|formerly|used to)\b")
_PARTS = re.compile(r"[,;.!?]+|\b(?:und|aber|sondern|and|but)\b|(?=\b(?:ohne|without)\b)")
_OF_MINE = re.compile(r"\s*(?:dass |that )?(?:mein\w*|unser\w*|my|our) (\w+)")
_ME = re.compile(r"\b(?:ich|i)\b")
# Words that say nothing by themselves. "nur", "ohne", "kurz" and the like are left out on purpose
_SMALL = frozenset("""
ich mich mir mein meine meinem meinen meiner meines wir uns unser unsere unserem unseren unserer du dich dir dein deine
es das der die den dem des dass ein eine einem einen einer eines und oder aber auch so als an am auf aus bei beim fur im in ins
mit nach seit um von vom zu zum zur bin bist ist sind sein habe hat haben hab werde wird
jetzt nun inzwischen mittlerweile wieder eigentlich gerade sehr wirklich gar ganz echt mehr immer bitte gern gerne
nicht kein keine keinem keinen keiner nie niemals weder noch war waren hatte hatten fruher ehemals
i me my mine we us our you your the a an and or but that this so as at by for from in into of on to with am are is be been
have has do does did m s t don doesn didn isn ve re ll
now again really very always please actually anymore longer not no never neither nor was were had formerly used
""".split())

# Words that go with every subject, as stems: "keine langen Antworten" does not deny "Antworte auf Deutsch" or "lange Reisen"
_GENERAL = re.compile(r"(?:antwort|answer|repl(?:y|ies)|respon[ds]|text|satz|satze|sentence|lang|kurz|gross|klein|gut|schlecht|viel|wenig|oft|"
                      r"selten|neu|alt|long|short|big|small|good|bad|much|many|few|often|new|old)(?:e[mnrs]?|s)?")


class _Word(NamedTuple):
    word: str
    # who it is about ("" nobody named, "me", or the noun after "my") and how it is said
    about: str
    denied: bool
    over: bool


def _stem(word: str) -> str:
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


def _folded(text: str) -> str:
    return re.sub(r"\s+", " ", fold_plain(text.replace("\u2019", "'"))).strip()


def _said(text: str) -> tuple[list[_Word], list[_Word]]:
    """All words of a note, and those that carry its parts: without the verb, which other parts share."""
    words: list[_Word] = []
    core: list[_Word] = []
    about = ""
    for part in _PARTS.split(_folded(text)):
        mine = _OF_MINE.match(part)
        about = _stem(mine[1]) if mine else "me" if _ME.search(part) else about
        denied, over = bool(_NOT.search(part)), bool(_OVER.search(part))
        own = [_Word(_stem(w), about, denied, over) for w in re.findall(r"\w+", part) if w not in _SMALL]
        words += own
        rest = [w for w in own if w.word != about]
        core += rest[1:] or rest
    return words, core


def _same_person(a: _Word, b: _Word) -> bool:
    return not a.about or not b.about or a.about == b.about


def _shared(new: list[_Word], old: list[_Word]) -> list[_Word]:
    return [w for w in new if any(o.word == w.word and _same_person(o, w) for o in old)]


def _otherwise(new: list[_Word], old: list[_Word]) -> bool:
    """Is a word of `new` in `old`, but only denied where it is not, or the other way round?"""
    for w in new:
        there = [o for o in old if o.word == w.word and _same_person(o, w)]
        if there and not any((o.denied, o.over) == (w.denied, w.over) for o in there):
            return True
    return False


def covers(old: str, new: str, share: float = 1.0) -> bool:
    """Does `old` already say what `new` says?"""
    words, core = _said(new)
    before, _ = _said(old)
    if not words or not before:
        return _folded(old).strip(" .!") == _folded(new).strip(" .!")
    if _otherwise(core, before) or any(w.word.isdigit() and not _shared([w], before) for w in words):
        return False
    return len(_shared(words, before)) / len(words) >= share


# ---- One of a kind --------------------------------------------------------------------------------
_FAMILY = ("tochter|sohn|kind|bruder|schwester|freund|freundin|kollege|kollegin|katze|hund|kater|haustier|enkel|enkelin|neffe|"
           "nichte|onkel|tante|cousin|cousine|daughter|son|child|brother|sister|friend|colleague|cat|dog|pet|nephew|niece|uncle|aunt|cousin")
_LANGUAGE = ("deutsch|englisch|franzosisch|spanisch|italienisch|turkisch|polnisch|russisch|ukrainisch|arabisch|niederlandisch|"
             "portugiesisch|german|english|french|spanish|italian|turkish|polish|russian|ukrainian|arabic|dutch|portuguese")
_ANSWER = r"(?=.*\b(?:antwort\w*|answer\w*|reply|replies|respond)\b|(?:bitte |please )?(?:schreib|sprich|write|speak)\b)"
_ONE_OF_A_KIND: tuple[tuple[str, re.Pattern[str]], ...] = tuple((name, re.compile(p)) for name, p in (
    ("home", r"\b(?:wohne|lebe) (?:\w+ ){0,4}?in (?!ein)|\bin (?!ein)\w+ (?:wohne|lebe)\b|\bnach \w+ (?:um)?gezogen\b|"
             r"\bi (?:\w+ )?live (?:\w+ ){0,3}?in (?!an? )|\b(?:i'm|i am) (?:\w+ )?living in (?!an? )|\bmoved to\b"),
    ("name", r"\bich heisse\b|\bheisse ich\b|\bmein name ist\b|\bmy name is\b|\bmy name's\b"),
    ("called", r"\bnenne? mich\b|\bcall me\b"),
    ("age", r"\b(?:ich bin|i am|i'm) (?:\w+ )?\d{1,3}\b(?: jahre alt| years old| ?$)"),
    ("employer", r"\barbeite (?:\w+ ){0,3}?(?:bei|fur)\b|\bi (?:\w+ )?work (?:\w+ ){0,2}?(?:at|for)\b"),
    ("job", r"\barbeite (?:\w+ ){0,3}?als\b|\bi (?:\w+ )?work (?:\w+ ){0,2}?as\b"),
    ("family status", r"\b(?:ich bin|i am|i'm)\b.*\b(?:verheiratet|ledig|geschieden|verwitwet|getrennt|married|single|divorced|widowed|separated)\b"),
    ("food", r"\b(?:ich (?:bin|esse|lebe|ernahre)|i am|i'm|i eat)\b.*\b(?:vegetarier\w*|vegetarisch|vegan\w*|fleisch|vegetarian|meat)\b"),
    ("language", rf"^{_ANSWER}.*\b(?:{_LANGUAGE})\b"),
    ("length", rf"^{_ANSWER}.*\b(?:kurz\w*|knapp\w*|lang\w*|ausfuhrlich\w*|detailliert\w*|short|brief\w*|concise\w*|long|detailed)\b"),
    ("address", r"\b(?:du|sie)ze?n?\b|\bper (?:du|sie)\b"),
))
_ONE_FOR_EACH = re.compile(r"\b(?:mein\w*|unser\w*|my|our) ((?:\w+ )?\w+) (ist|sind|heisst|lautet|is|are|is called)\b")
_RULE = re.compile(r"(?:bitte |please )?(?:antwort|schreib|sprich|nenn|duz|siez|sag|verwend|benutz|nutz|gib|fass|halt|erklar|answer|write|reply|"
                   r"respond|speak|call|use|keep|give|explain|say|always|never|immer|nie)")


def _kinds(text: str) -> set[str]:
    folded = _folded(text)
    kinds = {name for name, pattern in _ONE_OF_A_KIND if pattern.search(folded)}
    for thing, verb in _ONE_FOR_EACH.findall(folded):
        # several people of a family have a name each
        if thing != "name" and not (verb in ("heisst", "is called") and re.search(rf"\b(?:{_FAMILY})\b", thing)):
            kinds.add(f"my {thing}")
    return kinds


def against(old: str, new: str) -> bool:
    """Is `new` about what `old` says and not the same: a correction, an addition or another value?"""
    if covers(old, new):
        return False
    if _kinds(old) & _kinds(new):
        return True
    words, core = _said(new)
    before, before_core = _said(old)
    if not words or not before:
        return False
    if {w.word for w in words if not w.word.isdigit()} == {w.word for w in before if not w.word.isdigit()} and not _otherwise(core, before):
        return True  # only a number changed
    shared, back = len(_shared(words, before)), len(_shared(before, words))
    core, before_core = ([w for w in part if not _GENERAL.fullmatch(w.word)] for part in (core, before_core))
    if (_otherwise(core, before) or _otherwise(before_core, words)) and max(shared / len(words), back / len(before)) >= 0.5:
        return True
    return back == len(before) or shared / len(words) >= SAME_SHARE


def is_rule(text: str) -> bool:
    """How the person wants things ("Answer in English", "I like short answers"), not something about them: a project may have its own."""
    return _RULE.match(_folded(text)) is not None or bool(_kinds(text) & {"language", "length"})
