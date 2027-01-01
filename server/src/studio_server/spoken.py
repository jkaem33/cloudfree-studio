"""A text as a person would read it aloud, for the Piper voices.

eSpeak NG reads what stands there: "14. Juni" becomes two sentences, "18:30 Uhr" gets "Uhr" twice, "- 6 Decken" can begin
with "minus", "Nr. 5" is spelled, and the entries of a list run together. This writes such places out before `phonemes`
makes sounds of them. The rules know German and a little English; lists are the same in every language.
"""
import re
from collections.abc import Callable

_L = r"[^\W\d_]"  # a letter
Match = re.Match[str]


def spoken(text: str, language: str) -> str:
    """`language`: as the voice names it, such as "de" or "en-us"."""
    text = _lists(re.sub(r"[\u00a0\u202f]", " ", re.sub(r"\r\n?", "\n", text)))
    rules = _GERMAN if language.startswith("de") else _ENGLISH if language.startswith("en") else []
    for pattern, said in rules:
        text = re.sub(pattern, said, text)
    return text


_ENDS = re.compile(r"[.!?…:;,][\"'”“»)\]]*\s*$")  # a sentence or a clause ends here already
_ITEM = re.compile(r"[ \t]*(?:([-*+•·◦▪‣–—])|\d{1,3}[.)])[ \t]+(?=\S)")


def _lists(text: str) -> str:
    """Each entry of a list is a sentence of its own, and so is a line above it. Nobody reads the signs in front aloud."""
    out: list[str] = []
    entry = False
    for line in text.split("\n"):
        item = _ITEM.match(line)
        # an entry goes on in the next line if that begins further in or with a small letter
        goes_on = bool(line.strip()) and (line[0] in " \t" or line[0].islower())
        entry, was = bool(item) or entry and goes_on, entry
        if out and (item or was and not entry) and out[-1].strip() and not _ENDS.search(out[-1]):
            out[-1] = out[-1].rstrip() + "."
        out.append(line[item.end():] if item and item[1] else line)
    if entry and not _ENDS.search(out[-1]):
        out[-1] = out[-1].rstrip() + "."
    return "\n".join(out)


def _sentence_ends(m: Match) -> str:
    """"." if the dot an abbreviation or a number ends with also ends the sentence: nothing follows in the line, or a word
    that sentences begin with."""
    after = _NEXT.match(m.string, m.end())
    return "." if after and (after[1] is None or after[1] in _STARTS) else ""


_NEXT = re.compile(r"[\"”“»)]*(?:[ \t]*(?:\n|$)|\s+[\"„“«(]?(\w+))")
# Hardly ever a noun, so "Wir kommen am 3. Danach …" is two sentences and "am 3. Tag" is none
_STARTS = set("""Ab Aber Alle Alles Als Also Am An Auch Auf Aus Außerdem Bei Beide Bis Bitte Da Dabei Dafür Danach Danke Dann Das
Dazu Dein Deine Dem Den Denn Der Deshalb Die Dies Diese Dieser Dieses Doch Dort Du Ein Eine Einige Er Es Falls Für Gestern Heute
Hier Ich Ihr Ihre Im In Ist Ja Jede Jeder Jedes Jetzt Kein Keine Man Mein Meine Mit Nach Nein Nicht Noch Nun Nur Ob Oder Ohne Sein
Seine Seit So Sie Sind Trotzdem Über Um Und Unser Unsere Unter Viele Vielen Vom Von Vor Wann Warum Was Weil Welche Wenn Wer Wie Wir
Wo Zu Zuerst Zum Zur
And But He If In It No Or She So That The Then They This We You""".split())


def _word(short: str, long: str) -> tuple[str, Callable[[Match], str]]:
    """An abbreviation with its dots, as the word it stands for. It can also begin a sentence, but "Max." is a name."""
    first = f"[{short[0]}{short[0].upper()}]" if short != r"max\." else "m"
    return rf"(?<!\w){first}{short[1:]}", lambda m: long + _sentence_ends(m)


# ---------- German ----------

_ONES = ("null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn siebzehn "
         "achtzehn neunzehn").split()
_TENS = "zwanzig dreißig vierzig fünfzig sechzig siebzig achtzig neunzig".split()
_STEMS = {1: "erst", 3: "dritt", 6: "sext", 7: "siebt", 8: "acht"}  # eSpeak NG reads "sechsten" as "sechs Teen"
_MONTHS = "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split()
_SHORT_MONTHS = {name[:3]: name for name in _MONTHS} | {"Sept": "September", "Mrz": "März"}
_DAYS = dict(zip("Mo Di Mi Do Fr Sa So".split(), "Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag".split(), strict=True))
# Words that give the number behind them the ending "-en", and "der" does so behind a word of the second list
_DATIVE = set("am im vom zum zur beim dem den des einem einen einer jedem jeden bis ab seit vor nach".split())
_BEFORE_DER = set("in an auf aus bei mit nach seit von vor zu während hinter neben über unter zwischen ab innerhalb außerhalb".split())
_UNITS = {  # one, more
    "km/h": "ein Kilometer pro Stunde", "km²": "ein Quadratkilometer", "km": "ein Kilometer", "m²": "ein Quadratmeter",
    "qm": "ein Quadratmeter", "m³": "ein Kubikmeter", "m": "ein Meter", "cm": "ein Zentimeter", "mm": "ein Millimeter",
    "kg": "ein Kilogramm", "g": "ein Gramm", "mg": "ein Milligramm", "l": "ein Liter", "ml": "ein Milliliter", "°C": "ein Grad",
    "kW": "ein Kilowatt", "kWh": "eine Kilowattstunde/n", "GB": "ein Gigabyte", "MB": "ein Megabyte", "TB": "ein Terabyte",
    "h": "eine Stunde/n", "Std.": "eine Stunde/n", "min": "eine Minute/n", "Min.": "eine Minute/n", "Sek.": "eine Sekunde/n",
    "€": "ein Euro", "EUR": "ein Euro", "Euro": "ein Euro", "Uhr": "ein Uhr",
}


def _cardinal(number: int) -> str:
    """Below 100, with a gap where eSpeak NG stumbles over one long word."""
    if number < 20:
        return _ONES[number]
    tens, ones = divmod(number, 10)
    return (f"{'ein' if ones == 1 else _ONES[ones]}und " if ones else "") + _TENS[tens - 2]


def _ordinal(number: str, ending: str) -> str:
    n = int(number)
    return _STEMS.get(n, _cardinal(n) + ("t" if n < 20 else "st")) + ending


def _date(m: Match) -> str:
    """"am 3.5." and "3.5.2027" as "3. Mai 2027"."""
    before, day, month, year = m.groups()
    if not (1 <= int(day) <= 31 and 1 <= int(month) <= 12):
        return m[0]
    return f"{before or ''}{day}. {_MONTHS[int(month) - 1]}" + (f" {year}" if year else _sentence_ends(m))


def _in_month(m: Match) -> str:
    """"am 3. und 4. Mai", "14./15. Juni", "1. März": every number in front of a month."""
    before = (m["before"] or "").lower()
    ending = "en" if before in _DATIVE else "e" if before == "der" else "er"
    row = re.sub(r"\s*/\s*", " und ", re.sub(r"\s*[–-]\s*", " bis ", m["days"]))
    said = []
    for part in row.split():
        ending = "en" if part in _DATIVE and ending != "er" else ending
        said.append(_ordinal(part[:-1], ending) if part[0].isdigit() else part)
    month = m["month"].rstrip(".")
    return f"{m['before'] or ''}{m['space']}{' '.join(said)} {_SHORT_MONTHS.get(month, month)}"


def _rank(m: Match) -> str:
    """"im 3. Stock", "die 2. Klasse". Without such a word in front the number may be anything."""
    word, before = m["word"].lower(), (m["before"] or "").strip()
    dative = word in _DATIVE or word == "der" and (before.lower() in _BEFORE_DER or before[:1].isupper())
    ending = "en" if dative else "er" if word == "ein" else "e"
    return f"{m['before'] or ''}{m['word']} {_ordinal(m['number'], ending)}{_sentence_ends(m)}"


def _clock(m: Match) -> str:
    hour, minute = int(m[1]), int(m[2])
    return f"{'ein' if hour == 1 else hour} Uhr" + (f" {minute}" if minute else "")


def _money(m: Match) -> str:
    euros, cents = m[1], int(m[2])
    if euros == "0":
        return f"{cents} Cent"
    return f"{'ein' if euros == '1' else euros} Euro" + (f" {cents}" if cents else "")


def _unit(m: Match) -> str:
    one, _, more = _UNITS[m[2]].partition("/")
    return one if m[1] == "1" else f"{m[1]} {one.split(' ', 1)[1]}{more}"


_MONTH = rf"(?:{'|'.join(_MONTHS)}|(?:{'|'.join(_SHORT_MONTHS)})\.)(?!\w)"
_DAY = "|".join(_DAYS)
_RANK = r"(?i:der|die|das|dem|den|des|[ai]m|ins|vom|zu[mr]|beim|ein(?:e[mnrs]?)?|jede[mnrs]?)"
_GERMAN = [
    *(_word(short, long) for short, long in {
        r"z\. ?B\.": "zum Beispiel", r"d\. ?h\.": "das heißt", r"u\. ?a\.": "unter anderem", r"z\. ?T\.": "zum Teil",
        r"i\. ?d\. ?R\.": "in der Regel", r"u\. ?U\.": "unter Umständen", r"o\. ?Ä\.": "oder Ähnliches", r"u\. ?Ä\.": "und Ähnliches",
        r"v\. ?Chr\.": "vor Christus", r"n\. ?Chr\.": "nach Christus", r"bzw\.": "beziehungsweise", r"bspw\.": "beispielsweise",
        r"ca\.": "zirka", r"vgl\.": "vergleiche", r"ggf\.": "gegebenenfalls", r"evtl\.": "eventuell", r"inkl\.": "inklusive",
        r"zzgl\.": "zuzüglich", r"max\.": "maximal", r"mind\.": "mindestens", r"geb\.": "geboren", r"usw\.": "und so weiter",
        r"Dr\.": "Doktor", r"Prof\.": "Professor", r"Hr\.": "Herr", r"Tel\.": "Telefon", r"Str\.": "Straße", r"Jh\.": "Jahrhundert",
        r"Mio\.": "Millionen", r"Mrd\.": "Milliarden", r"Nr\.": "Nummer", r"Abs\.(?= ?\d)": "Absatz", r"Art\.(?= ?\d)": "Artikel",
        r"Kap\.(?= ?\d)": "Kapitel", r"S\.(?= ?\d)": "Seite", r"St\.(?= [A-ZÄÖÜ])": "Sankt",
    }.items()),
    (rf"(?<={_L})str\.", lambda m: "straße" + _sentence_ends(m)),
    (rf"(?<!\w)({_DAY})\.? ?[–-] ?({_DAY})(?!\w)\.?", lambda m: f"{_DAYS[m[1]]} bis {_DAYS[m[2]]}"),
    (rf"(?<!\w)({_DAY})\.,? (?=\d)", lambda m: f"{_DAYS[m[1]]}, "),
    # Dates first, before another rule takes their dots. Without a year only behind a word: "1.2." can be a chapter
    (r"(?<![\d.,])(?<!ersion )()(\d{1,2})\. ?(\d{1,2})\. ?(\d{4}|\d{2})(?![\d.]*\d)", _date),
    (r"(?i:(\b(?:am|ab|bis|vom|zum|seit|de[mnr]) |tag, ))(\d{1,2})\. ?(\d{1,2})\.()(?!\d)", _date),
    (rf"(?:(?<!\w)(?P<before>{_L}+))?(?P<space>\s*)(?<![\d.,])(?P<days>\d{{1,2}}\.(?:(?:\s*[/–-]\s*|\s(?:und|oder|bis|bis zum)\s)\d{{1,2}}\.)*)"
     rf"\s?(?P<month>{_MONTH})", _in_month),
    (rf"(?P<before>(?<!\w){_L}+\s+)?(?<!\w)(?P<word>{_RANK}) (?P<number>\d{{1,2}})\.(?=\s|$)", _rank),
    # "1995" is "neunzehnhundert 95" as a year, but not as a number of things
    (rf"(?P<before>(?<!\w)(?:{'|'.join(_MONTHS)}|Jahre?[ns]?|Anfang|Mitte|Ende|[Ss]eit|Sommer|Herbst|Winter|Frühjahr|Frühling) )"
     rf"(?P<century>1[1-9])(?P<year>\d\d)(?![\d.,:]*\d|\s?[€%])",
     lambda m: f"{m['before']}{_ONES[int(m['century'])]}hundert" + (f" {int(m['year'])}" if int(m["year"]) else "")),
    (r"(?<!\w)(1[1-9])([1-9]0)er(?!\w)", lambda m: f"{_ONES[int(m[1])]}hundert {_cardinal(int(m[2]))}er"),
    (r"(?<=\d)\s?[–-]\s?(?=\d{1,2}(?:[:.]\d\d)?\s?Uhr)|(?<=\d)\s?–\s?(?=\d)", " bis "),
    (rf"(?<![\w-])([1-9]\d{{0,3}})-([1-9]\d{{0,3}})(?=\s?(?:€|%|{_L}))", r"\1 bis \2"),
    (r"(?<![\d:.,])([01]?\d|2[0-4]):([0-5]\d)(?![\d:])(?!\s?(?:Std|Stunden|[Mm]in|h\b))(?:\s?Uhr\b)?", _clock),
    (r"(?<![\d:.,])([01]?\d|2[0-4])\.([0-5]\d)\s?Uhr\b", _clock),
    (r"(?<![\w.,])([1-9]\d*(?:,\d+)?)\s?[x×](?=\s?\d|\s|$)\s?", r"\1 mal "),
    (r"(?<![\d.,])(\d[\d.]*),(\d\d)\s?(?:€|EUR\b|Euro\b)", _money),
    (rf"(?<![\w.,])(\d[\d.]*(?:,\d+)?)\s?({'|'.join(map(re.escape, sorted(_UNITS, key=len, reverse=True)))})(?![\w²³/])", _unit),
]

# ---------- English ----------

_ENGLISH = [
    (r"(?<!\w)Ms\.?(?= [A-Z])", "Miz"),
    (r"(?<!\w)(Dr|Mr|Mrs|Prof|St|Gen|Sen)\.(?= [A-Z])", r"\1"),
    (r"(?<!\w)[Nn]o\.(?= ?\d)", "number"),
    _word(r"approx\.", "approximately"), _word(r"vs\.", "versus"),
    (r"(?<![\d:.,])(1?\d|2[0-4]):00(?![\d:])(?=\s?(?:[ap]\.?m\b))", r"\1"),
    (r"(?<![\d:.,])(1?\d|2[0-4]):0([1-9])(?![\d:])", r"\1 oh \2"),
    (r"\$(\d[\d,]*)\.(\d\d)(?!\d)", lambda m: f"{m[1]} dollars" + (f" {int(m[2])}" if int(m[2]) else "")),
    (r"\$(\d[\d,]*)(?![\d.,]*\d)(?! (?:million|billion|thousand))", r"\1 dollars"),
    (r"(?<=\d)\s?–\s?(?=\d)", " to "),
    (r"(?<![\w-])([1-9]\d{0,3})-([1-9]\d{0,3})(?=\s?(?:%|[a-z]))", r"\1 to \2"),
]
