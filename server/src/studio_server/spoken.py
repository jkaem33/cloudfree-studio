"""A text as a person would read it aloud, for the Piper voices.

eSpeak NG reads what stands there: "14. Juni" becomes two sentences, "18:30 Uhr" gets "Uhr" twice, "- 6 Decken" can begin
with "minus", "Nr. 5" is spelled, and the entries of a list run together. This writes such places out before `phonemes`
makes sounds of them. The rules know German and a little English; lists are the same in every language. A wrong reading is worse
than a clumsy one: where a place can mean something else (a version, a number of an invoice, an address), it stays as it is.
"""
import re
from collections.abc import Callable

_L = r"[^\W\d_]"  # a letter
Match = re.Match[str]


def spoken(text: str, language: str) -> str:
    """`language`: as the voice names it, such as "de" or "en-us"."""
    text = _lists(re.sub(r"[\u00a0\u202f]", " ", re.sub(r"\r\n?", "\n", text.replace(_HELD, ""))))
    rules = _GERMAN if language.startswith("de") else _ENGLISH if language.startswith("en") else []
    if not rules:
        return text
    addresses = _ADDRESS.findall(text)
    text = _ADDRESS.sub(_HELD, text)
    for pattern, said in rules:
        text = re.sub(pattern, said, text)
    kept = iter(addresses)
    return re.sub(_HELD, lambda _: next(kept), text)


_HELD = "\ue000"  # stands for an address while the rules work
_ADDRESS = re.compile(r"(?:https?://|www\.)[^\s<>\"]+|[\w.+-]{1,64}@[\w-]{1,64}(?:\.[\w-]{1,64})+"
                      r"|(?<![\w.])[\w-]{1,64}(?:\.[\w-]{1,64}){0,4}\.(?:de|com|org|net|eu|at|ch|info|io|pdf|docx?|xlsx?|txt|jpe?g|png|zip)(?![\w.-]*\w)(?:/[^\s<>\"]*)?")


_ENDS = re.compile(r"[.!?…:;,][\"'”“»)\]]*\s*$")  # a sentence or a clause ends here already
_ITEM = re.compile(r"[ \t]*(?:([-*+•·◦▪‣–—])|\d{1,3}[.)])[ \t]+(?=\S)")
_WANTS_NUMBER = re.compile(r"(?<!\w)(?i:am|im|vom|zu[mr]|beim|de[mnrs]|die|das|bis|ab|seit)[ \t]*$")


def _lists(text: str) -> str:
    """Each entry of a list is a sentence of its own, and so is a line above it. Nobody reads the signs in front aloud."""
    out: list[str] = []
    entry = False
    for line in text.split("\n"):
        item = _ITEM.match(line)
        if item and not item[1] and out and _WANTS_NUMBER.search(out[-1]):
            item = None  # "… am\n12. Mai …"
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
Wo Zu Zuerst Zum Zur Anschließend Dadurch Daher Damals Damit Daran Darauf Daraus Darin Darüber Darum Davon Davor Dort Ebenso Erst Etwa
Jedoch Nachdem Natürlich Schließlich Sobald Sogar Somit Später Während Zudem Zusätzlich
And But He If In It No Or She So That The Then They This We You""".split())


def _word(short: str, long: str) -> tuple[str, Callable[[Match], str]]:
    """An abbreviation with its dots, as the word it stands for. It can also begin a sentence, but "Max." is a name."""
    first = f"[{short[0]}{short[0].upper()}]" if short != r"max\." else "m"
    return rf"(?<![\w.@/-]){first}{short[1:]}(?![a-zß-ÿ])", lambda m: long + _sentence_ends(m)


def _before(short: str, long: str) -> tuple[str, Callable[[Match], str]]:
    """The same for one that something always follows, also in the next line: its dot ends no sentence."""
    return _word(short, long)[0], lambda m: long + ("" if re.compile(r"[ \t]*\n?[ \t]*\S").match(m.string, m.end()) else ".")


# ---------- German ----------

_ONES = ("null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn siebzehn "
         "achtzehn neunzehn").split()
_TENS = "zwanzig dreißig vierzig fünfzig sechzig siebzig achtzig neunzig".split()
_STEMS = {1: "erst", 3: "dritt", 6: "sext", 7: "siebt", 8: "acht"}  # eSpeak NG reads "sechsten" as "sechs Teen"
_MONTHS = "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split()
_SHORT_MONTHS = {name[:3]: name for name in _MONTHS} | {"Sept": "September", "Mrz": "März"}
_DAYS = dict(zip("Mo Di Mi Do Fr Sa So".split(), "Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag".split(), strict=True))
# Words that give the number behind them the ending "-en", and "der" does so behind a word of the second list
_DATIVE = set("""am im vom zum zur beim dem den des einem einen einer jedem jeden bis ab seit vor nach spätestens einschließlich
zwischen auf für per gegen mit um &""".split())
_NEUTER = set("""Mal Kind Auto Haus Buch Jahr Spiel Tor Rad Zimmer Bild Glas Stück Kapitel Semester Gleis Treffen Gespräch Problem Beispiel Angebot
Konto Paket Quartal Halbjahr Date Team Ei Bier Bett Fahrrad Gericht Geschoss Obergeschoss Stockwerk Viertel Drittel Ziel Thema Lied Album Schreiben Gutachten Verfahren Leben Essen Rennen Vorhaben Opfer Fenster
Foto Video Projekt Gerät Tier Land Training Meeting Wochenende Exemplar Formular Modell Produkt Urteil""".split())
_NEUTER_ENDS = re.compile(r"(?:nis|ment|chen|lein|(?<![aA])(?<!Irrt)(?<!Reicht)um)$")
# "Kommt der 2. Bus?": "der" behind one of these is no "of the"
_VERBS = set("Kommt Ist War Wird Wurde Hat Fährt Geht Findet Beginnt Startet Steht Kann Muss Darf Soll Will Gilt Endet Bleibt".split())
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
    hundreds, n = divmod(int(number), 100)
    first = f"{_ONES[hundreds] if hundreds > 1 else ''}hundert" if hundreds else ""
    return first + ("st" if first and not n else _STEMS.get(n, _cardinal(n) + ("t" if n < 20 else "st"))) + ending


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
        said.append(_ordinal(part.rstrip(".,"), ending) + part.partition(".")[2] if part[0].isdigit() else part)
    month = m["month"].rstrip(".")
    return f"{m['before'] or ''}{m['space']}{' '.join(said)} {_SHORT_MONTHS.get(month, month)}{_sentence_ends(m) if m['month'] != month else ''}"


def _rank(m: Match) -> str:
    """"im 3. Stock", "die 2. Klasse", "im 1. und 2. Semester". Without such a word in front the number may be anything."""
    word, before, end = m["word"].lower(), (m["before"] or "").strip(), _sentence_ends(m)
    dative = word in _DATIVE or word[-2:] in ("em", "en") or word == "der" and (
        before.lower() in _BEFORE_DER or before[:1].isupper() and before not in _STARTS and before not in _VERBS)
    if end and (word in ("die", "eine", "einer") or word == "der" and dative):
        return m[0]  # "Er hat eine 2."
    noun = re.compile(r"\s+(\w+)").match(m.string, m.end())
    bare = word in ("ein", "mein", "dein", "sein", "ihr", "unser", "euer", "kein")
    ending = "en" if dative else "e" if not bare else "es" if noun and (noun[1] in _NEUTER or _NEUTER_ENDS.search(noun[1])) else "er"
    return f"{m['before'] or ''}{m['word']}{m['space']}{_row(m['number'], ending)}{end}"


def _row(numbers: str, ending: str) -> str:
    """"1. und 2.", "5./6.", "3.-5."."""
    row = re.sub(r"\s*/\s*", " und ", re.sub(r"\s*[–-]\s*", " bis ", numbers))
    return re.sub(r"(\d+)\.", lambda m: _ordinal(m[1], ending), row)


def _dates(m: Match) -> str:
    """"24.07. - 06.09.2027", "Vom 10.-12.5.", "30.4./1.5.": both as "24. Juli bis 6. September 2027"."""
    day, month, year, to, day2, month2, year2 = m.groups()
    if not (1 <= int(day) <= 31 and 1 <= int(day2) <= 31 and 1 <= int(month or 1) <= 12 and 1 <= int(month2) <= 12):
        return m[0]
    # without a year or such a word in front it may be chapters
    if not (year or year2 or _DATED.search(m.string, max(0, m.start() - 30), m.start()) or month and min(map(len, (day, month, day2, month2))) == 2):
        return m[0]
    return (f"{day}." + (f" {_MONTHS[int(month) - 1]}" if month else "") + (f" {year}" if year else "") + (" und " if to == "/" else " bis ")
            + f"{day2}. {_MONTHS[int(month2) - 1]}" + (f" {year2}" if year2 else _sentence_ends(m)))


_DATED = re.compile(r"(?<!\w)(?i:am|vom|ab|von|bis|zum|seit|ferien|urlaub|zeitraum|geschlossen|geöffnet|termine?)[ :]{1,2}$")


def _score(m: Match) -> str:
    """"endet 31:28", "schlägt Dänemark 24:23", but not "endet 18:30" or "gewinnt am Abend um 20:15"."""
    words, first, last = m.groups()
    time = len(last) == 2 and int(first) < 24 and int(last) < 60
    word = words.lower().split()
    if time and (word[-1] in ("um", "ab", "bis", "gegen", "am", "vor", "nach") or word[0].startswith("endet") and "mit" not in word):
        return m[0]
    return f"{words}{first} zu {last}"


def _halves(m: Match) -> str:
    """"31:28 (15:14)": the second one is the score at half-time. But "19:30 (Einlass 18:30)" and "19:30 (18:30)" are times."""
    a, b, c, d = map(int, m.groups())
    return m[0] if c > a or d > b or b % 15 == d % 15 == 0 and a < 24 else f"{a} zu {b} ({c} zu {d})"


def _hour(m: Match) -> str:
    """"um 18 h", "ab 13 h": a time, not how long."""
    early = int(m[2]) < 6 and not m[3] and not re.match(r"(?i:um|gegen|uhrzeit|beginn|einlass|abfahrt|ankunft|anpfiff)", m[1])
    return m[0] if early else f"{m[1]}{m[2]}:{m[3] or '00'} Uhr"


def _clock(m: Match) -> str:
    hour, minute = int(m[1]), int(m[2])
    return f"{'ein' if hour == 1 else hour} Uhr" + (f" {minute}" if minute else "")


def _money(m: Match) -> str:
    euros, cents = m[1], int(m[2])
    if euros == "0":
        return f"{cents} Cent"
    return f"{'ein' if euros == '1' else euros} Euro" + (f" {cents}" if cents else "")


# "§ 100g", "Klasse 7g", "Lindenweg 5g"
# "§ 100g", "Klasse 7g", "Lindenweg 5g", "die Klassen 5g und 7h"
_NO_UNIT = re.compile(r"(?:§|(?<!\w)(?:Klassen?|Nr\.|Nummer|Abs\.|Absatz|Art\.|Artikel|Rn\.|Aufgabe)|(?i:straße|weg|platz|allee|gasse))\s*$")
_NAMED = re.compile(r"(?:(?<!\w)(?:der|die|Klassen? \d+[a-z](?: und|,))|(?i:ring|damm|ufer|markt|hang|hof|steig|berg|graben)) $")
_AFTER_DATIVE = re.compile(r"(?<!\w)(?i:in|nach|vor|seit|mit|von|bei|aus|zu) $")


def _one(m: Match) -> str:
    """"1 Std." is "eine Stunde", "nach 1 Std." is "nach einer Stunde"."""
    return "einer" if _AFTER_DATIVE.search(m.string, max(0, m.start() - 20), m.start()) else "eine"


def _unit(m: Match) -> str:
    before = m.string[max(0, m.start() - 20):m.start()]
    if m[2] in "ghml" and (_NO_UNIT.search(before) or m[0][-2].isdigit() and (_NAMED.search(before) or re.match(r", \d{5}(?!\d)", m.string[m.end():]))):
        return m[0]
    if m[2] == "h" and re.search(r"(?<!\d )bis $", before):
        return m[0]  # "geöffnet bis 18 h", "hält bis 18 h"
    one, _, more = _UNITS[m[2]].partition("/")
    if m[1] == "1" and m[2] not in ("€", "EUR", "Euro", "Uhr") and _one(m) == "einer":
        one = one.replace("eine ", "einer ").replace("ein ", "einem ", 1)
    return (one if m[1] == "1" else f"{m[1]} {one.split(' ', 1)[1]}{more}") + (_sentence_ends(m) if m[2].endswith(".") else "")


_NUMBER = r"(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?"


def _value(number: str) -> float:
    return float(number.replace(".", "").replace(",", "."))


def _span(to: str) -> Callable[[Match], str]:
    """"3-4 Eier", "100-200 €" and "0,5 - 1,0 mg", but not "Rechnung 2025-118", "Boeing 737-800" or "3-1 gewonnen"."""
    def said(m: Match) -> str:
        first, last = _value(m[1]), _value(m[3])
        whole = m[1].isdigit() and m[3].isdigit() and m[2] == "-" and m[1][0] != "0"
        years = 1800 < first < last < first + 100 and last < 2200
        return f"{m[1]} {to} {m[3]}" if first < last and (m[4] or whole and (last < 100 or years)) else m[0]
    return said


_IS_NUMBER = re.compile(r"(?<!\w)(?i:Tel|Telefon|Fax|Mobil|phone|call|number|Nummer|Nr|Rechnung|invoice|IBAN)[.:]?(?: is)? [\d +()/]{0,12}$")


def _dash(to: str) -> tuple[str, Callable[[Match], str]]:
    """"1914–1918" and "10 – 15 Minuten". With spaces it can be a pause or a minus: "Unfall auf der A 5 – 3 Verletzte"."""
    def said(m: Match) -> str:
        first, last = (float(re.sub(r"[.,:]\d{1,2}$", "", number).replace(".", "").replace(",", "").replace(":", "")) for number in (m[1], m[3]))
        times = ":" in m[1] and ":" in m[3]
        if m[2] != "–" and (not first < last <= 10 * max(first, 1) or re.match(r"0\d", m[1])):
            return m[0]
        if not times and (last < first or re.match(r"0\d\d", m[1]) or _IS_NUMBER.search(m.string, max(0, m.start() - 30), m.start())):
            return m[0]
        return f"{m[1]} {to} {m[3]}"
    return r"(?<![\d.,:–])(\d+(?:[.,:]\d+){0,4})(–| ?– ?)(\d+(?:[.,:]\d+){0,4})(?![\d–])", said


_UNIT = "|".join(map(re.escape, sorted(_UNITS, key=len, reverse=True)))
_MONTH = rf"(?:{'|'.join(_MONTHS)}|(?:{'|'.join(_SHORT_MONTHS)})\.)(?!\w)"
_DAY = "|".join(_DAYS)
_RANK = r"(?i:der|die|das|dem|den|des|[ai]m|ins|vom|zu[mr]|beim|(?:[mdsk]?ein|ihr|unser|eu?er)(?:e[mnrs]?)?|eure[mnrs]?|jede[mnrs]?)"
_HOUR = r"(?:[01]?\d|2[0-4])"
_TIME = r"(?:(?:[01]?\d|2[0-3]):[0-5]\d|24:00)"
_GERMAN = [
    (r"((?:§|Abs\.) ?\d+[a-z]?) S\.(?= ?\d)", r"\1 Satz"),
    (r"(?<![\w.,-])1 ?(Mio|Mrd)\.", lambda m: f"{_one(m)} {'Million' if m[1] == 'Mio' else 'Milliarde'}{_sentence_ends(m)}"),
    (rf"(?<![\w–-])Fr\.(?= (Dr\.|Prof\.|[A-ZÄÖÜ]{_L}+))", lambda m: m[0] if m[1] in _STARTS else "Frau"),
    *(_before(short, long) for short, long in {
        r"z\. ?B\.": "zum Beispiel", r"d\. ?h\.": "das heißt", r"bzw\.": "beziehungsweise", r"bspw\.": "beispielsweise", r"ca\.": "zirka",
        r"vgl\.": "vergleiche", r"ggf\.": "gegebenenfalls", r"max\.": "maximal", r"mind\.": "mindestens", r"geb\.": "geboren",
        r"Dr\.": "Doktor", r"Prof\.": "Professor", r"Hr\.": "Herr", r"Tel\.": "Telefon", r"Nr\.": "Nummer", r"Abs\.(?= ?\d)": "Absatz",
        r"Art\.(?= ?\d)": "Artikel", r"Kap\.(?= ?\d)": "Kapitel", r"S\.(?= ?\d)": "Seite",
    }.items()),
    (r"(?<=\d) ?St\.(?= [A-ZÄÖÜ])", " Stück"), (r"(?<!\w)St\.(?= [A-ZÄÖÜ])", "Sankt"),
    *(_word(short, long) for short, long in {
        r"u\. ?a\.": "unter anderem", r"z\. ?T\.": "zum Teil", r"i\. ?d\. ?R\.": "in der Regel", r"u\. ?U\.": "unter Umständen",
        r"o\. ?Ä\.": "oder Ähnliches", r"u\. ?Ä\.": "und Ähnliches", r"v\. ?Chr\.": "vor Christus", r"n\. ?Chr\.": "nach Christus",
        r"evtl\.": "eventuell", r"inkl\.": "inklusive", r"zzgl\.": "zuzüglich", r"usw\.": "und so weiter", r"Str\.": "Straße",
        r"Jh\.": "Jahrhundert", r"Mio\.": "Millionen", r"Mrd\.": "Milliarden",
    }.items()),
    (rf"(?<={_L})(?<!illu)(?<!egi)str\.(?![a-zß-ÿ])", lambda m: "straße" + _sentence_ends(m)),
    (rf"(?<!\w)({_DAY})\.? ?[–-] ?({_DAY})(?!\w)(\.?)", lambda m: f"{_DAYS[m[1]]} bis {_DAYS[m[2]]}{_sentence_ends(m) if m[3] else ''}"),
    (rf"(?<!\w)({_DAY})\.,? (?=\d)(?!(?<=Fr\. )\d+(?:\.[–—-]|[.,]\d\d(?!\s?(?:[\d.–-]|Uhr))))", lambda m: f"{_DAYS[m[1]]}, "),  # not francs
    # Dates first, before another rule takes their dots. Without a year only behind a word: "1.2." can be a chapter. A year of
    # two digits needs such a word as well or two digits everywhere: "Python 3.11.12"
    (r"(?<![\d.,])(?<!ersion )(\d{1,2})\. ?(?:(\d{1,2})\. ?(\d{4}|\d\d)?)?\s?([–/-]|bis(?: zum)?)\s?(\d{1,2})\. ?(\d{1,2})\.(?: ?(\d{4}|\d\d))?(?![\d.]*\d)", _dates),
    (r"(?<![\d.,])(?<!ersion )()(\d{1,2})\. ?(\d{1,2})\. ?(\d{4})(?![\d.]*\d)", _date),
    (r"(?<![\w.,])(?<!ersion )()(\d\d)\.(\d\d)\.(\d\d)(?![\d.]*\d)", _date),
    (rf"(?i:(\bvom \d{{1,2}}\. ?(?:\d{{1,2}}\.(?:\d{{4}}|\d\d)?|{_MONTH}(?: \d{{4}})?)))\s?[–-]\s?(?=\d{{1,2}}\. ?(?:\d{{1,2}}\.|{_MONTH}))", r"\1 bis "),
    (r"(?i:(\bam \d{1,2}\. ?\d{1,2}\. und )(?=\d{1,2}\. ?\d{1,2}\.(?!\d)))", r"\1am "),
    (r"(?i:(\b(?:am|ab|bis|vom|zum|seit|de[mnr]|spätestens|einschließlich) |tag, ))(\d{1,2})\. ?(\d{1,2})\.(\d\d)?(?!\d)", _date),
    (rf"(?:(?<!\w)(?P<before>{_L}+))?(?P<space>\s{{0,3}}[*_]{{0,3}})(?<![\d.,])(?P<days>\d{{1,2}}\.(?:(?:\s?[/–-]\s?|\s(?:und|oder|bis|bis zum)\s|,\s)\d{{1,2}}\.){{0,9}})"
     rf"\s?(?P<month>{_MONTH})", _in_month),
    (rf"(?P<before>(?<!\w){_L}+\s+)?(?<!\w)(?P<word>{_RANK})(?P<space>\s)(?P<number>\d{{1,3}}\.(?:\s?(?:und|oder|bis|[/,–-])\s?\d{{1,3}}\.){{0,5}})(?=\s|$)", _rank),
    # "1995" is "neunzehnhundert 95" as a year, but not as a number of things
    (rf"(?P<before>(?<!\w)(?:{'|'.join(_MONTHS)}|Jahre?[ns]?|Anfang|Mitte|Ende|[Ss]eit|Sommer|Herbst|Winter|Frühjahr|Frühling) )"
     rf"(?P<century>1[1-9])(?P<year>\d\d)(?![\d.,:]*\d|\s?[€%])",
     lambda m: f"{m['before']}{_ONES[int(m['century'])]}hundert" + (f" {int(m['year'])}" if int(m["year"]) else "")),
    (r"(?<!\w)(1[1-9])([1-9]0)er(?!\w)", lambda m: f"{_ONES[int(m[1])]}hundert {_cardinal(int(m[2]))}er"),
    # "8.30-12.00 Uhr", "um 10.00, 12.00 und 14.00 Uhr"
    (rf"(?<![\d:.,])({_HOUR})\.([0-5]\d)(?=(?:,? ?(?:bis|und|oder|[,/–-]) ?{_HOUR}(?:[:.][0-5]\d)?){{1,5}} ?Uhr\b)", r"\1:\2"),
    (rf"(?<![\d:.,])({_TIME})\s?[–-]\s?(?={_TIME}(?!\d|[:.,]\d))", r"\1 bis "),
    (rf"(?i:(\b(?:von|geöffnet|{_DAY}|\w+tags?),? ))({_HOUR})(?::([0-5]\d))?(?: ?h)? ?(?:[–-]|bis) ?({_HOUR})(?::([0-5]\d))? ?h\b",
     lambda m: f"{m[1]}{m[2]}:{m[3] or '00'} Uhr bis {m[4]}:{m[5] or '00'} Uhr"),
    # "9 – 18 Uhr", "1914–1918", "3-4 Eier"
    (rf"(?<![\d.,:/-])({_HOUR}(?:[:.]\d\d)?(?:\s?Uhr)?)\s?[–-]\s?(?={_HOUR}(?:[:.]\d\d)?\s?Uhr)", r"\1 bis "),
    _dash("bis"),
    (rf"(?<![\w.,:/-])({_NUMBER}\s?({_UNIT}))\s?[–-]\s?(?={_NUMBER}\s?\2(?![\w²³/]))", r"\1 bis "),
    (rf"(?<![\w.,:/-])({_NUMBER})(-| - )({_NUMBER})(?=\s?(?:([€%]|(?:{_UNIT}|Minuten|Stunden|Tagen?|Wochen|Monaten?|Jahren?|Gramm|Metern?|Kilometern?|Seiten|Personen"
     rf"|Prozent|Grad)(?![\w²³/]))|{_L}))", _span("bis")),
    # results and scales, which look like a time
    (r"(?i:(\b(?:Maßstab|\w*verhältnis|gewinnt|gewinnen|gewann|siegte?|verliert|verlor|endete?|Endstand|Ergebnis|Halbzeit|steht es|besiegte?n?|schlägt|schlug|führte?|führen)"
     r":? (?:[^\W\d]+ ){0,3}))(\d{1,3}):(\d{1,3})(?![\d:]|\s?Uhr|,\d| \()", _score),
    (r"(?<![\d:.,])(\d{1,3}):(\d{1,3})(?=[ -](?:Stimmen|Siege?|Führung|Niederlage|Erfolg|Toren?)\b|(?: \w+){0,2} (?:verdünn|misch|gemischt))", r"\1 zu \2"),
    (r"(?<![\d:.,])(\d{1,3}):(\d{1,3}) \((\d{1,2}):(\d{1,2})\)", _halves),
    # how long something takes
    (r"(?<![\d:.,])(\d{1,2}):([0-5]\d)\s?(?=(?:Std\b|Stunden))(?:Std\.?|Stunden)", lambda m: f"{m[1]} Stunde{'n' * (m[1] != '1')}" + (f" {int(m[2])}" if int(m[2]) else "")),
    (r"(?<![\d:.,])(\d{1,2}):([0-5]\d)(,\d{1,3})?(?:\s?(?:Min\.|Minuten|[Mm]in\b)|(?= lang\b))",
     lambda m: f"{m[1] if m[1] != '1' else _one(m)} Minute{'n' * (m[1] != '1')} {int(m[2])}{m[3] or ''}"),
    (rf"(?i:(\b(?:um|gegen|ab|Beginn:?|Ende:?|Schluss:?|Start:?|Uhrzeit:?|Einlass:?|Abfahrt:?|Ankunft:?|Anpfiff:?) ))({_HOUR})(?:[:.]([0-5]\d))? ?h\b(?! (?:ver|läng|spät|früh|kürz|mehr|zurück|nach|vor))", _hour),
    (r"(?i:(?<!dauer )(?<!dauer: )(?<!dauert )(?<!zeit )(?<!zeit: ))(?<![\d:.,])((?:[01]?\d|2[0-3]):[0-5]\d) ?h\b", r"\1 Uhr"),
    (rf"(?<![\d:.,])(?={_TIME}(?!\d))(\d{{1,2}}):(\d\d)(?!\d|[:,.]\d)(?!\s?(?:[Mm]in\b|h\b))(?:\s?Uhr\b)?", _clock),
    (rf"(?<![\d:.,])({_HOUR})\.([0-5]\d)\s?Uhr\b", _clock),
    (r"(?<![\w.,])([1-9]\d*(?:,\d+)?)\s?[x×](?=\s?\d|\s|$)(?!\s?[=+·]|\s?[–-]\s?[\dxyz])\s?", r"\1 mal "),
    # eSpeak NG says "minus" only in front of a digit, and "-1 €" loses it
    (r"(?<![^\s(:])(?<!\d )[-−–](?=\d)", "minus "),
    (r"(?<![\d.,])(\d[\d.]*),(\d\d)\s?(?:€|EUR\b|Euro\b)", _money),
    (rf"(?<![\w.,:])(\d[\d.]*(?:,\d+)?)\s?({_UNIT})(?![\w²³/])", _unit),
]

# ---------- English ----------

_AMOUNT = r"(?i:(?!\s?(?:[kmb]\b|bn\b|[mbtr]+illion|thousand)))"  # "$5M" and "$1.25 million" stay


def _dollars(m: Match) -> str:
    """"$5" is five dollars, but "a $5 bill" a five dollar bill."""
    one = m[1] == "1" or re.search(r"(?<!\w)(?i:an?) $", m.string[max(0, m.start() - 4):m.start()]) and re.match(r" [a-z]", m.string[m.end():])
    return f"{m[1]} dollar" + ("" if one else "s")


_ENGLISH = [
    (r"(?<!\w)Ms\.?(?=\s[A-Z])", "Miz"),
    (r"(?<!\w)(Dr|Mr|Mrs|Prof|St|Gen|Sen)\.(?=\s([A-Z]\w*))", lambda m: m[0] if m[1] == "St" and m[2] in _STARTS else m[1]),
    (r"(?<!\w)(?<!said )(?<!say )(?<!says )(?<!\? )[Nn]o\.(?= ?\d)(?! ?\d+ (?:seconds|minutes|hours|days|weeks|months|years|people|others)\b)", "number"),
    _before(r"approx\.", "approximately"), _before(r"vs\.", "versus"),
    (rf"(?<![\d:.,])(1?\d(?::\d\d)?(?:\s?(?i:[ap]\.?m\.?))?)\s?[–-]\s?(?=1?\d(?::\d\d)?\s?(?i:[ap]\.?m\b))|(?<![\d:.,])({_TIME})\s?[–-]\s?(?={_TIME}(?![\d:]))",
     lambda m: f"{m[1] or m[2]} to "),
    (r"(?<![\d:.,])(1?\d|2[0-4]):00(?![\d:])(?=\s?(?i:[ap]\.?m\b))", r"\1"),
    (r"(?<![\d:.,])(0?\d|1\d|2[0-4]):00(?![\d:]|[.,]\d)(?! (?:minutes|min|hours|long|left|remaining)\b)", lambda m: f"{int(m[1])} o'clock"),
    (r"(?<![\d:.,])(1?\d|2[0-4]):0([1-9])(?![\d:])", r"\1 oh \2"),
    (rf"(?<![A-Za-z])\$(\d+(?:,\d{{3}})*)\s?[–-]\s?\$?(\d+(?:,\d{{3}})*)(?![\d,.]*\d){_AMOUNT}",
     lambda m: f"{m[1]} to {m[2]} dollars" if int(m[1].replace(",", "")) < int(m[2].replace(",", "")) else m[0]),
    (rf"(?<![A-Za-z])\$(\d+(?:,\d{{3}})*)\.(\d\d)(?!\d){_AMOUNT}", lambda m: _dollars(m) + (f" {int(m[2])}" if int(m[2]) else "")),
    (rf"(?<![A-Za-z])\$(\d+(?:,\d{{3}})*)(?![\d,.]*\d){_AMOUNT}", lambda m: _dollars(m)),
    _dash("to"),
    (r"(?<![\w.,/-])([1-9]\d{0,3})(-)([1-9]\d{0,3})(?=\s?(?:(%|(?:minutes|hours|days|years|people|pages|percent|miles|km|kg|g|ml)\b)|[a-z]))", _span("to")),
]
